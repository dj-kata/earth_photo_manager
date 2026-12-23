"""Expiration is a distinct same-session condition; no real photos needed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from ipaddress import IPv4Interface

from src.mobile_search import IDLE_SECONDS, MAX_EXPIRED_IDS, SearchExpired
from src.mobile_server import Gallery, MobileServer


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base=Path(self.tmp.name).resolve()
        self.root=base/"photos";self.root.mkdir()
        for i in range(65):
            (self.root/f"photo{i:03}.jpg").touch()
        self.gallery=Gallery([self.root],base/"cache",1280)
        self.server=MobileServer(IPv4Interface("127.0.0.1/8"),0,self.gallery)
        self.addCleanup(self.server.stop)
        self.client=build_opener(ProxyHandler({}))
        self.search=self.gallery.search

    def req(self,path,body=None,cancel=False):
        data=b"" if cancel else json.dumps(body).encode() if body is not None else None
        with self.client.open(Request(self.server.url+path,data=data,headers={"Content-Type":"application/json"} if body is not None else {}),timeout=4) as r:
            return json.load(r)

    def start(self,**extra):
        key=self.req("search/start",dict(scope="all",**extra))["job"]
        for _ in range(500):
            s=self.req(f"search/{key}/status")
            if s["status"]=="complete":return key
            self.assertNotIn(s["status"],("failed","cancelled"))
            time.sleep(.01)
        self.fail("job timeout")

    def age(self,key,seconds=IDLE_SECONDS+1):
        with self.search.lock:
            self.search.jobs[key].touched -= seconds

    def error(self,path,code,body=None):
        with self.assertRaises(HTTPError) as caught:
            self.req(path)
        self.assertEqual(caught.exception.code,code)
        if body is not None:self.assertEqual(json.loads(caught.exception.read()),body)

    def test_known_expiry_distinguished_from_wrong_and_cancelled(self):
        a=self.start();b=self.start()
        page=self.req(f"search/{a}/page/0")
        self.age(a)
        self.error(f"search/{a}/page/{page['next']}",410,{"error":"search_expired"})
        self.error("search/unknown/page/0",404)
        self.assertEqual(self.req(f"search/{b}/status")["count"],65)
        self.req(f"search/{b}/cancel",cancel=True)
        self.start()
        self.error(f"search/{b}/page/0",404)

    def test_permission_change_and_shutdown_are_not_expiry(self):
        key=self.start();self.age(key)
        self.gallery.status_database=self.root/"missing.db"
        self.error(f"search/{key}/page/0",404)
        self.gallery.status_database=None
        with self.assertRaises(SearchExpired):self.search.poll(key)
        self.search.close()
        with self.assertRaises(ValueError) as e:self.search.poll(key)
        self.assertNotIsInstance(e.exception,SearchExpired)

    def test_locate_id_after_shift_and_delete_and_previous_cursor(self):
        old=self.start()
        anchor=self.req(f"search/{old}/page/0")["items"][59]["id"]
        (self.root/"first000.jpg").touch();(self.root/"first001.jpg").touch()
        new=self.start(rescan=True)
        pos=self.req(f"search/{new}/locate/{anchor}")
        self.assertEqual(pos,dict(found=True,cursor=f"{new}.60",index=1))
        page=self.req(f"search/{new}/page/{pos['cursor']}")
        self.assertEqual(page["previous"],"0")
        self.assertEqual(page["items"][1]["id"],anchor)
        self.assertEqual(page["items"][2]["name"],"photo060.jpg")
        (self.root/"photo059.jpg").unlink()
        self.assertEqual(self.req(f"search/{new}/locate/{anchor}"),dict(found=False,cursor="0",index=0))
        # Expiration tombstones contain only bounded IDs/permission flags.
        self.age(old);self.error(f"search/{old}/status",410,{"error":"search_expired"})
        self.assertLessEqual(len(self.search.expired_ids),MAX_EXPIRED_IDS)
        self.assertNotIn(old,self.search.jobs)

    def test_touch_extends_only_one_active_result(self):
        a=self.start();b=self.start()
        self.age(a,IDLE_SECONDS-1);self.age(b,IDLE_SECONDS-1)
        self.assertEqual(self.req(f"search/{a}/touch"),{"ok":True})
        self.age(a,2);self.age(b,2)
        self.assertEqual(self.req(f"search/{a}/status")["count"],65)
        self.error(f"search/{b}/status",410,{"error":"search_expired"})
