"""Synthetic local storage benchmark; no existing photos or metadata are read.

Run from repo root:
python -m misc.benchmark_mobile_search --count 100 10000 100000
python -m misc.benchmark_mobile_search --count 10000 --files-per-folder 10 --continuous
python -m misc.benchmark_mobile_search --busy-probe
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Interface
import json
from pathlib import Path
from statistics import median
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, sleep
import tracemalloc
from urllib.request import Request, urlopen

from PySide6.QtGui import QImage
from src.mobile_search import Conditions, Job
from src.mobile_server import Gallery, MobileServer
from src.tag_store import TagStore


def p95(values):
    return sorted(values)[min(len(values)-1,int(.95*len(values)))]


def stats(values, failures):
    return dict(requests=len(values)+failures, failures=failures,
                median_ms=round(median(values),2) if values else None,
                p95_ms=round(p95(values),2) if values else None)


def busy_probe(repeats):
    """25 one-photo folders; count actual wait calls, not fixed estimates."""
    with TemporaryDirectory() as temp:
        base=Path(temp).resolve();root=base/"photos";root.mkdir()
        for i in range(25):
            directory=root/f"d{i:02}";directory.mkdir()
            (directory/"photo.jpg").touch()
        gallery=Gallery([root],base/"cache",1280)
        try:
            record={}
            expected=None
            for busy in (False, True):
                times=[];waits=[];wait_times=[]
                for _ in range(repeats):
                    job=Job(("all",), Conditions(),False,False)
                    calls=0;wait_time=0.0
                    original=job.stop.wait
                    def wait(seconds):
                        nonlocal calls,wait_time
                        calls+=1
                        start=perf_counter()
                        try:return original(seconds)
                        finally:wait_time+=perf_counter()-start
                    job.stop.wait=wait
                    start=perf_counter()
                    if busy:
                        with gallery.browsing():snapshot=gallery.search._scan(job)
                    else:
                        snapshot=gallery.search._scan(job)
                    times.append((perf_counter()-start)*1000)
                    waits.append(calls);wait_times.append(wait_time*1000)
                    if expected is None:expected=snapshot.entries
                    assert len(snapshot.entries)==25 and snapshot.entries==expected
                record["busy" if busy else "idle"]=dict(median_ms=round(median(times),2),
                    wait_calls_median=median(waits),wait_ms_median=round(median(wait_times),2),
                    entries=len(expected))
            return dict(folders=25,repeats=repeats,**record)
        finally:
            gallery.search.close()


def bench(count,repeats,trace=False,files_per_folder=100,continuous=False):
    with TemporaryDirectory() as temp:
        base=Path(temp).resolve();root=base/"photos";root.mkdir()
        folder=root;paths=[]
        for i in range(count):
            if count>100 and i%files_per_folder==0:
                folder=root/f"d{i//files_per_folder:05}";folder.mkdir()
            path=folder/f"photo{i:06}.jpg";path.touch();paths.append(str(path))
        # Real independently decodable, distinct JPEGs for browsing. Remaining
        # search-only candidates can be dummy files (filtering never decodes).
        real=paths[:min(24,count)]
        for i,path in enumerate(real):
            img=QImage(640,480,QImage.Format.Format_RGB32)
            img.fill(0xff305f8f+i*0x00010100)
            assert img.save(path,"JPEG")
        store=TagStore(base/"tags.db");tag=store.create_tag("synthetic","#123456",None,{})
        with sqlite3.connect(store.database_path) as db:
            db.executemany("INSERT INTO image_tags VALUES(?,?,?)",((p,tag.id,0) for p in paths[::7]))
            db.executemany("INSERT INTO image_statuses(path,favorite,posted) VALUES(?,?,?)",((p,1,1) for p in paths[::11]))
        def new_server(cache):
            gallery=Gallery([root],base/cache,1280,tag_database=store.database_path,status_database=store.database_path)
            return gallery, MobileServer(IPv4Interface("127.0.0.1/8"),0,gallery)
        gallery,server=new_server("cache")
        def req(endpoint,body=None,cancel=False,raw=False):
            data=b"" if cancel else json.dumps(body).encode() if body is not None else None
            with urlopen(Request(server.url+endpoint,data=data,headers={"Content-Type":"application/json"} if body is not None else {}),timeout=10) as response:
                return response.read() if raw else json.load(response)
        def timed(endpoint,raw=False):
            start=perf_counter();payload=req(endpoint,raw=raw)
            if raw:assert payload[:2]==b"\xff\xd8"  # real JPEG, not an error body
            return (perf_counter()-start)*1000
        def browse_endpoints(i):
            path=Path(real[i%len(real)])
            directory=gallery.item(root,path.parent,True)["id"]
            image=gallery.item(root,path,False)["id"]
            return (("list","list/"+directory+"/0",False),
                    ("thumb","thumb/"+image,True),
                    ("preview","preview/"+image,True))
        def browse(stop,cycles=None,started=None):
            values=defaultdict(list);failures=defaultdict(int);i=0
            while (cycles is None or i<cycles) and not stop.is_set():
                for kind,endpoint,raw in browse_endpoints(i):
                    if stop.is_set():break
                    if started is not None:started.set()
                    try:values[kind].append(timed(endpoint,raw))
                    except (OSError,ValueError,AssertionError):failures[kind]+=1
                i+=1
            return {kind:stats(values[kind],failures[kind]) for kind in ("list","thumb","preview")}
        def start(c,rescan=False):
            return req("search/start",dict(scope="all",conditions=c,rescan=rescan))["job"]
        progress=[]
        def finish(key):
            while True:
                s=req(f"search/{key}/status")
                if len(progress)<1000:
                    sample=(s["stage"],s["folders"],s["photos"])
                    if not progress or sample!=progress[-1]:progress.append(sample)
                if s["status"]=="complete":return s
                if s["status"] not in ("running","queued"):raise RuntimeError(s["status"])
                sleep(.005)
        def end(key):req(f"search/{key}/cancel",cancel=True)
        try:
            # In continuous mode, each run gets separate cold thumbnail and
            # preview caches. The OS filesystem cache is not flushed.
            baseline=None;during=None
            if continuous:
                baseline=browse(Event(),cycles=len(real))
                server.stop()
                gallery,server=new_server("cache-during")
            else:
                baseline=[timed(endpoint,raw) for _,endpoint,raw in browse_endpoints(0) if not endpoint.startswith("thumb/")]
            if trace:tracemalloc.start()
            t=perf_counter();key=start({});accepted=(perf_counter()-t)*1000
            if continuous:
                stop=Event()
                with ThreadPoolExecutor(1) as pool:
                    future=pool.submit(browse,stop)
                    try:s=finish(key);complete=(perf_counter()-t)*1000
                    finally:stop.set()
                    during=future.result(timeout=20)
            else:
                during=[timed(endpoint,raw) for _,endpoint,raw in browse_endpoints(0) if not endpoint.startswith("thumb/")]
                s=finish(key);complete=(perf_counter()-t)*1000
            page=req(f"search/{key}/page/0");first=(perf_counter()-t)*1000
            assert s["count"]==count and len(page["items"])==min(count,60)
            if page["next"]:
                assert len(req(f"search/{key}/page/{page['next']}")["items"])==min(60,count-60)
            peak=None
            if trace:
                _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
            first_progress=len(progress)
            end(key);scans=gallery.search.scans;sql=gallery.search.sql_reads
            times=[]
            conditions=[({"include":[tag.id]},len(paths[::7])),({"posted":"yes"},len(paths[::11])),
                        ({"name":"photo000001"},int(count>1)),({"name":"not-found"},0),({},count)]
            for i in range(repeats):
                c,expected=conditions[i%len(conditions)]
                t=perf_counter();key=start(c);status=finish(key);page=req(f"search/{key}/page/0")
                times.append((perf_counter()-t)*1000)
                assert status["count"]==expected and len(page["items"])==min(60,expected)
                end(key)
            condition_scans=gallery.search.scans-scans
            condition_sql=gallery.search.sql_reads-sql
            assert condition_scans==0
            # Cancel a rescan during independent browsing and immediately
            # queue another. Measure actual future completion, not only ACK.
            with ThreadPoolExecutor(2) as pool:
                stop=Event();started=Event()
                browsing=pool.submit(browse,stop,started=started)
                try:
                    assert started.wait(3)
                    key=start({},True)
                    old=gallery.search.jobs[key].future
                    phase=req(f"search/{key}/status")["status"]
                    t=perf_counter();end(key);cancel=(perf_counter()-t)*1000
                    old_done=pool.submit(lambda: (old.result(timeout=20),(perf_counter()-t)*1000)[1])
                    accepted_next=perf_counter();key=start({"name":"photo000001"})
                    next_ms=(perf_counter()-accepted_next)*1000
                    status=finish(key);next_complete_ms=(perf_counter()-accepted_next)*1000
                    assert status["count"]==int(count>1)
                    end(key)
                    old_end_ms=old_done.result(timeout=20)
                finally:stop.set()
                cancel_browsing=browsing.result(timeout=20)
            result=dict(count=count,repeats=repeats,accept_ms=round(accepted,2),complete_ms=round(complete,2),
                        first_ms=round(first,2),peak_mib=round(peak/1048576,2) if peak is not None else None,
                        folders=s["folders"],traced=trace,files_per_folder=files_per_folder,continuous=continuous,
                        apply_median_ms=round(median(times),2),apply_p95_ms=round(p95(times),2),
                        rescans=condition_scans,condition_sql_reads=condition_sql,
                        progress_changes=first_progress, cancel_status_before=phase,cancel_ms=round(cancel,2),
                        old_end_ms=round(old_end_ms,2),next_accept_ms=round(next_ms,2),
                        next_complete_ms=round(next_complete_ms,2),cancel_browsing=cancel_browsing)
            if continuous:result.update(baseline_browsing=baseline,during_browsing=during)
            else:result.update(baseline_list_preview_ms=[round(x,2) for x in baseline],
                               during_list_preview_ms=[round(x,2) for x in during])
            return result
        finally:
            server.stop();store.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count",type=int,nargs="+",default=[100,10000,100000])
    parser.add_argument("--repeats",type=int,default=10)
    parser.add_argument("--trace",action="store_true",help="Measure Python allocation peak; slows initial traversal")
    parser.add_argument("--files-per-folder",type=int,default=100)
    parser.add_argument("--continuous",action="store_true",help="Repeat real HTTP list/thumb/preview during the entire search")
    parser.add_argument("--busy-probe",action="store_true",help="25 one-photo directories under continuous busy state")
    args=parser.parse_args()
    if args.repeats<1 or args.files_per_folder<1 or min(args.count)<1:parser.error("positive counts/repeats required")
    if args.busy_probe:print(json.dumps(busy_probe(args.repeats)),flush=True)
    else:
        for count in args.count:
            print(json.dumps(bench(count,args.repeats,args.trace,args.files_per_folder,args.continuous)),flush=True)
