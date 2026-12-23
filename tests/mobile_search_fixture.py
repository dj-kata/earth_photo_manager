"""Synthetic browser fixture served by the actual Gallery HTTPServer."""
import sys
from ipaddress import IPv4Interface
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtGui import QImage
from src.mobile_server import Gallery, MobileServer
from src.tag_store import TagStore

with TemporaryDirectory() as tmp:
    base=Path(tmp).resolve()
    root=base/"写真置き場"; a=root/"A"; b=a/"B"; b.mkdir(parents=True)
    other=base/"別の写真置き場";other.mkdir()
    store=TagStore(base/"tags.db")
    category=store.create_category("分類")
    tag=store.create_tag("旅行","#196b9f",category.id,{})
    tag2=store.create_tag("人物A","#c23c5b",None,{})
    for i in range(65):
        path=b/f"photo{i:03}.jpg"
        img=QImage(180,120,QImage.Format.Format_RGB32)
        img.fill(0xff000000 | ((i*37%255)<<16) | 0x5080)
        img.save(str(path))
        store.set_image_tag_ids(path,[tag.id] if i<60 else [tag.id,tag2.id])
        store.set_image_favorite(path,True)
    img.save(str(other/"other.jpg"))
    gallery=Gallery([root,other],base/"cache",1280,tag_database=store.database_path,status_database=store.database_path)
    server=MobileServer(IPv4Interface("127.0.0.1/8"),0,gallery)
    try:
        print(server.url,flush=True)
        sys.stdin.readline()
    finally:
        for work in server.stop():
            try:work.result(timeout=5)
            except Exception:pass
        store.close()
