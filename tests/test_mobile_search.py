"""Real HTTP and SQLite regression coverage; no personal files."""
import json
from ipaddress import IPv4Interface
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from src.mobile_search import Conditions
from src.mobile_server import Gallery, MobileServer
from src.tag_store import TagStore


class SearchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "photos"
        self.child = self.root / "子"
        self.other = self.base / "Other"
        for p in (self.child,self.other):
            p.mkdir(parents=True)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        (self.cache/"hidden.jpg").touch()
        self.db = TagStore(self.base/"tag.db")
        self.addCleanup(self.db.close)
        cat1=self.db.create_category("人")
        cat2=self.db.create_category("場所")
        self.a=self.db.create_tag("同名","#123456",cat1.id,{})
        self.b=self.db.create_tag("同名","#234567",cat2.id,{})
        self.c=self.db.create_tag("除外","#345678",None,{})
        self.disabled=self.db.create_tag("停止","#456789",None,{})
        self.db.update_tag(self.disabled.id,self.disabled.name,self.disabled.color,None,{},disabled=True)
        self.paths=[]
        for i in range(70):
            p=self.child/f"{i:03}.JPG"
            p.touch();self.paths.append(p)
            if i>=5:
                self.db.set_image_tag_ids(p,[self.a.id] if i%2 else [self.a.id,self.b.id])
            if i%3==0:
                self.db.set_image_favorite(p,True)
            if i%5==0:
                self.db.set_image_posted(p,True)
        self.untagged=self.root/"日本語[1].jpg";self.untagged.touch()
        self.dup=self.other/"010.JPG";self.dup.touch()
        self.db.set_image_tag_ids(self.dup,[self.c.id])
        self.db.set_image_tag_ids(self.paths[0],[self.disabled.id])
        self.db.set_image_tag_ids(self.cache/"hidden.jpg",[self.c.id])
        self.unshared=self.base/"outside.jpg";self.unshared.touch()
        self.secret=self.db.create_tag("Private","#abcdef",None,{})
        self.db.set_image_tag_ids(self.unshared,[self.secret.id])
        self.gallery=Gallery([self.root,self.child,self.other],self.cache,1280,
                             tag_database=self.db.database_path,status_database=self.db.database_path)
        self.server=MobileServer(IPv4Interface("127.0.0.1/8"),0,self.gallery)
        self.addCleanup(self.server.stop)
        self.key=self.gallery.item(self.root,self.root,True)["id"]

    def request(self,path,body=None,*,cancel=False):
        data=b"" if cancel else json.dumps(body).encode() if body is not None else None
        with urlopen(Request(self.server.url+path,data=data,
                             headers={"Content-Type":"application/json"} if body is not None else {}),timeout=4) as response:
            return json.load(response)

    def start(self, conditions=None, scope="all", **more):
        return self.request("search/start",dict(scope=scope,folder=self.key,conditions=conditions or {},**more))["job"]

    def wait(self,key):
        for _ in range(500):
            s=self.request(f"search/{key}/status")
            if s["status"] not in ("queued","running"):
                return s
            time.sleep(.01)
        self.fail("search timeout")

    def result(self,key):
        final=self.wait(key)
        self.assertEqual(final["status"],"complete")
        out=[]
        cursor="0"
        while cursor is not None:
            r=self.request(f"search/{key}/page/{cursor}")
            out.extend(r["items"]);cursor=r["next"]
        self.assertEqual(len(out),final["count"])
        self.assertEqual(len({item["id"] for item in out}),len(out))
        return out,final

    def paths_for(self,items):
        return {self.gallery._decode(item["id"])[1] for item in items}

    def test_conditions_and_pagination_dedup(self):
        with patch("src.mobile_server.jpeg",side_effect=AssertionError("decode")),patch("src.mobile_server.mobile_thumbnail",side_effect=AssertionError("thumbnail")):
            all_items,info=self.result(self.start())
            self.assertEqual(self.paths_for(all_items),set(self.paths+[self.untagged,self.dup]))
            self.assertNotIn(self.secret.id,[t["id"] for t in info["tags"]])
            self.assertNotIn(self.disabled.id,[t["id"] for t in info["tags"]])
            self.assertNotIn(str(self.base),str(all_items))
            self.assertEqual(len([x for x in all_items if x["name"]=="010.JPG"]),2)
            cases=(
                (dict(include=[self.a.id,self.b.id]),{p for i,p in enumerate(self.paths) if i>=5 and i%2==0}),
                (dict(include=[self.a.id,self.c.id],logic="or",exclude=[self.b.id],favorite="yes",posted="no"),
                 {p for i,p in enumerate(self.paths) if i>=5 and i%2 and i%3==0 and i%5!=0}),
                (dict(untagged=True),set(self.paths[1:5]+[self.untagged])),
                (dict(exclude=[self.c.id],posted="no"),{p for i,p in enumerate(self.paths) if i%5!=0}|{self.untagged}),
                (dict(name="日本語[1].JPG",posted="no"),{self.untagged}),
                (dict(name="069.jpg"),{self.paths[69]}),
            )
            # Release completed jobs while keeping the shared scope snapshot.
            for condition,expected in cases:
                key=self.start(condition)
                items,_=self.result(key)
                self.assertEqual(self.paths_for(items),expected)
                self.request(f"search/{key}/cancel",cancel=True)
            self.assertEqual(self.gallery.search.scans,1)

    def test_scope_refresh_and_metadata_update(self):
        key=self.start(scope="current")
        rows,_=self.result(key);self.assertEqual(self.paths_for(rows),{self.untagged})
        key=self.start(scope="descendants")
        rows,_=self.result(key);self.assertEqual(self.paths_for(rows),set(self.paths+[self.untagged]))
        # Changes to DB conditions reuse the listing, additions require rescan.
        self.db.set_image_tag_ids(self.untagged,[self.a.id])
        new=self.root/"new.JPG";new.touch()
        key=self.start({"include":[self.a.id]},scope="descendants")
        rows,_=self.result(key);self.assertIn(self.untagged,self.paths_for(rows))
        self.assertNotIn(new,self.paths_for(rows));self.assertEqual(self.gallery.search.scans,2)
        key=self.start(scope="descendants",rescan=True)
        rows,_=self.result(key);self.assertIn(new,self.paths_for(rows));self.assertEqual(self.gallery.search.scans,3)

    def test_permissions_invalid_and_db_fail_closed(self):
        self.gallery.tag_database=None
        self.gallery.status_database=None
        self.assertEqual(self.request("search/capabilities"),dict(tags=False,statuses=False))
        for c in (dict(untagged=True),dict(include=[self.a.id]),dict(posted="no"),dict(favorite="yes")):
            with self.assertRaises(HTTPError):self.start(c)
        rows,info=self.result(self.start(dict(name="069")))
        self.assertEqual(info["tags"],[]);self.assertEqual(self.paths_for(rows),{self.paths[69]})
        self.assertNotIn("tags",rows[0])
        self.gallery.tag_database=self.base/"missing.db"
        self.assertEqual(self.wait(self.start(dict(untagged=True)))["status"],"failed")
        self.gallery.tag_database=self.db.database_path
        for c in (dict(include=[self.a.id],exclude=[self.a.id]),dict(include=[self.a.id],untagged=True)):
            with self.assertRaises(HTTPError):self.start(c)

    def test_missing_and_out_of_scope_tags_are_not_inferred(self):
        key=self.start(dict(include=[self.secret.id]))
        self.assertEqual(self.wait(key)["count"],0)
        key=self.start(dict(exclude=[self.secret.id]))
        self.assertEqual(self.wait(key)["count"],72)
        key=self.start(dict(include=[self.disabled.id]))
        self.assertEqual(self.wait(key)["status"],"failed")
        # Remove the only use of an enabled tag while retaining the file
        # snapshot. Reapplying it returns zero rather than a DB error.
        self.db.set_image_tag_ids(self.dup,[])
        key=self.start(dict(include=[self.c.id]))
        self.assertEqual(self.wait(key)["count"],0)
        self.assertEqual(self.gallery.search.scans,1)

    def test_two_clients_cancel_and_cursor_isolation(self):
        first=self.start()
        self.assertEqual(self.wait(first)["status"],"complete")
        page=self.request(f"search/{first}/page/0")
        self.assertEqual(len(page["items"]),60)
        second=self.start(dict(name="069"))
        self.assertEqual(self.wait(second)["count"],1)
        with self.assertRaises(HTTPError):self.request(f"search/{second}/page/{page['next']}")
        self.request(f"search/{second}/cancel",cancel=True)
        self.assertEqual(self.request(f"search/{second}/status")["status"],"cancelled")
        self.assertEqual(len(self.request(f"search/{first}/page/{page['next']}")["items"]),12)
        self.paths[69].unlink()
        rows,_=self.result(first)
        self.assertEqual(sum(bool(x.get("unavailable")) for x in rows),1)

    def test_background_progress_and_cancel(self):
        started=threading.Event();release=threading.Event()
        search=self.gallery.search
        original=search._scan
        def slow(job):
            started.set();release.wait(3);return original(job)
        with patch.object(search,"_scan",side_effect=slow):
            key=self.start()
            self.assertTrue(started.wait(2))
            self.assertIsNone(self.request(f"search/{key}/status")["count"])
            self.assertTrue(self.request(f"list/{self.key}/0")["items"])
            self.request(f"search/{key}/cancel",cancel=True)
            release.set()
            self.assertEqual(self.wait(key)["status"],"cancelled")
            self.assertEqual(self.wait(self.start())["status"],"complete")

    def test_same_scope_shared_scan_and_independent_completed_results(self):
        started=threading.Event();release=threading.Event()
        search=self.gallery.search
        original=search._scan
        def slow(job):
            started.set();release.wait(3);return original(job)
        with patch.object(search,"_scan",side_effect=slow):
            a=self.start()
            self.assertTrue(started.wait(2))
            b=self.start(dict(name="069"))
            release.set()
            self.assertEqual(self.wait(a)["count"],72)
            self.assertEqual(self.wait(b)["count"],1)
            self.assertEqual(search.scans,1)
            self.request(f"search/{a}/cancel",cancel=True)
            self.assertEqual(self.wait(b)["count"],1)

    def test_status_only_and_tag_only_permission(self):
        self.gallery.tag_database=None
        rows,info=self.result(self.start(dict(favorite="yes")))
        self.assertEqual(self.paths_for(rows),{p for i,p in enumerate(self.paths) if i%3==0})
        self.assertEqual(info["tags"],[])
        self.gallery.tag_database=self.db.database_path
        self.gallery.status_database=None
        with self.assertRaises(HTTPError): self.start(dict(posted="yes"))
        rows,info=self.result(self.start(dict(include=[self.a.id])))
        self.assertEqual(self.paths_for(rows),set(self.paths[5:]))
        self.assertTrue(info["tags"])

    def test_link_and_internal_roots(self):
        try:
            (self.root/"link").symlink_to(self.other,target_is_directory=True)
        except OSError:
            pass
        old_cache=self.root/"old-cache"
        nested=old_cache/"ab";nested.mkdir(parents=True)
        (nested/"secret.jpg").touch()
        self.db.set_image_tag_ids(nested/"secret.jpg",[self.secret.id])
        self.gallery.internal=(*self.gallery.internal,old_cache.resolve())
        rows,info=self.result(self.start())
        self.assertEqual(self.paths_for(rows),set(self.paths+[self.untagged,self.dup]))
        self.assertNotIn(self.secret.id,[t["id"] for t in info["tags"]])

    def test_truth_table(self):
        c=Conditions.parse(dict(include=["a","b"],logic="or",exclude=["c"],favorite="yes",posted="no"),True,True)
        for tags, fav, posted in (({"a"},True,False),({"b"},True,False),({"a","c"},True,False),({"a"},False,False),({"a"},True,True),(set(),True,False)):
            self.assertEqual(c.matches("x",tags,fav,posted),bool(tags&{"a","b"}) and "c" not in tags and fav and not posted)


if __name__=="__main__":
    unittest.main()
