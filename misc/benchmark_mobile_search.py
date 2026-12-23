"""Synthetic local storage benchmark; no existing photos or metadata are read.

Run from repo root: python -m misc.benchmark_mobile_search --count 100 10000 100000
"""
import argparse
from ipaddress import IPv4Interface
import json
from pathlib import Path
from statistics import median
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter,sleep
import tracemalloc
from urllib.request import Request,urlopen

from PySide6.QtGui import QImage
from src.mobile_server import Gallery,MobileServer
from src.tag_store import TagStore


def bench(count,repeats,trace=False):
    with TemporaryDirectory() as temp:
        base=Path(temp).resolve();root=base/"photos";root.mkdir()
        folder=root
        paths=[]
        for i in range(count):
            if count>100 and i%100==0:
                folder=root/f"d{i//100:04}";folder.mkdir()
            path=folder/f"photo{i:06}.jpg";path.touch();paths.append(str(path))
        # One normal existing JPEG, independent of the synthetic search candidates.
        img=QImage(160,120,QImage.Format.Format_RGB32);img.fill(0xff305f8f);img.save(paths[0])
        store=TagStore(base/"tags.db");tag=store.create_tag("synthetic","#123456",None,{})
        with sqlite3.connect(store.database_path) as db:
            db.executemany("INSERT INTO image_tags VALUES(?,?,?)",((p,tag.id,0) for p in paths[::7]))
            db.executemany("INSERT INTO image_statuses(path,favorite,posted) VALUES(?,?,?)",((p,1,1) for p in paths[::11]))
        gallery=Gallery([root],base/"cache",1280,tag_database=store.database_path,status_database=store.database_path)
        server=MobileServer(IPv4Interface("127.0.0.1/8"),0,gallery)
        def req(endpoint,body=None,cancel=False,raw=False):
            data=b"" if cancel else json.dumps(body).encode() if body is not None else None
            with urlopen(Request(server.url+endpoint,data=data,headers={"Content-Type":"application/json"} if body is not None else {}),timeout=10) as response:
                return response.read() if raw else json.load(response)
        def timed(endpoint,raw=False):
            t=perf_counter();req(endpoint,raw=raw);return (perf_counter()-t)*1000
        def start(c,rescan=False):
            return req("search/start",dict(scope="all",conditions=c,rescan=rescan))["job"]
        def finish(key):
            while True:
                s=req(f"search/{key}/status")
                if s["status"]=="complete":return s
                if s["status"] not in ("running","queued"):raise RuntimeError(s["status"])
                sleep(.005)
        def end(key):req(f"search/{key}/cancel",cancel=True)
        def p95(values):return sorted(values)[min(len(values)-1,int(.95*len(values)))]
        try:
            direct=gallery.item(root,Path(paths[0]).parent,True)["id"]
            preview=gallery.item(root,Path(paths[0]),False)["id"]
            baseline=[timed("list/"+direct+"/0"),timed("preview/"+preview,raw=True)]
            if trace:tracemalloc.start()
            t=perf_counter();key=start({});accepted=(perf_counter()-t)*1000
            during=[timed("list/"+direct+"/0"),timed("preview/"+preview,raw=True)]
            s=finish(key);complete=(perf_counter()-t)*1000
            page=req(f"search/{key}/page/0");first=(perf_counter()-t)*1000
            assert s["count"]==count and len(page["items"])==60
            assert len(req(f"search/{key}/page/{page['next']}")["items"])==min(60,count-60)
            peak=None
            if trace:
                _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
            end(key)
            scans=gallery.search.scans;sql=gallery.search.sql_reads
            times=[]
            conditions=[({"include":[tag.id]},len(paths[::7])),({"posted":"yes"},len(paths[::11])),
                        ({"name":"photo000001"},1),({"name":"not-found"},0),({},count)]
            for i in range(repeats):
                c,expected=conditions[i%len(conditions)]
                t=perf_counter();key=start(c);status=finish(key);page=req(f"search/{key}/page/0")
                times.append((perf_counter()-t)*1000)
                assert status["count"]==expected and len(page["items"])==min(60,expected)
                end(key)
            condition_scans=gallery.search.scans-scans
            condition_sql=gallery.search.sql_reads-sql
            assert condition_scans==0
            # Cancel a queued/running job, then start again; independent result.
            key=start({},True);t=perf_counter();end(key);cancel=(perf_counter()-t)*1000
            key=start({"name":"photo000001"});assert finish(key)["count"]==1;end(key)
            return dict(count=count,repeats=repeats,accept_ms=round(accepted,2),complete_ms=round(complete,2),
                        first_ms=round(first,2),peak_mib=round(peak/1048576,2) if peak is not None else None,folders=s["folders"],traced=trace,
                        apply_median_ms=round(median(times),2),apply_p95_ms=round(p95(times),2),
                        rescans=condition_scans,
                        condition_sql_reads=condition_sql,
                        baseline_list_preview_ms=[round(x,2) for x in baseline],
                        during_list_preview_ms=[round(x,2) for x in during],cancel_ms=round(cancel,2))
        finally:
            server.stop();store.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count",type=int,nargs="+",default=[100,10000,100000])
    parser.add_argument("--repeats",type=int,default=10)
    parser.add_argument("--trace",action="store_true",help="Measure Python allocation peak; slows initial traversal")
    args=parser.parse_args()
    for count in args.count:
        print(json.dumps(bench(count,args.repeats,args.trace)),flush=True)
