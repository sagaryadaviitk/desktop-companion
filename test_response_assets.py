from contextlib import closing
import base64
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from response_assets import ResponseAssets, photo
from test_companion import make_history, CHAT


class ResponseAssetsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.history=make_history(self.root)
        self.assets=ResponseAssets(self.root/'assets.sqlite',self.history)
        self.image=b'\x89PNG\r\n\x1a\nfixture'
        self.encoded=base64.b64encode(self.image).decode()

    def test_report_link_survives_closed_preview_and_is_scoped(self):
        path=self.root/'report.html';path.write_text('<details open>Evidence</details>')
        alias='http://127.0.0.1:5000/report.html'
        url=self.assets.publish(CHAT,path,alias)
        path.unlink()
        card,=self.assets.listing(CHAT)
        self.assertIn(alias,card['aliases'])
        self.assertEqual(card['url'],url)
        ident=url.split('/')[-1]
        self.assertIn(b'Evidence',self.assets.read(CHAT,'shared',ident)[0])
        self.assertEqual(self.assets.listing('other'),[])
        with self.assertRaises(KeyError):self.assets.read('other','shared',ident)

    def test_thread_output_link_serves_only_files_in_its_own_output_tree(self):
        folder=self.history.home/'visualizations/2026/12/02'/CHAT;folder.mkdir(parents=True)
        path=folder/'report.html';path.write_text('<p>Report</p>')
        cards=self.assets.output_links(CHAT,[{'role':'assistant','text':'[Open](<'+str(path)+'>)'}])
        token=cards[0]['url'].split('/')[-1]
        self.assertEqual(self.assets.read(CHAT,'output',token),(b'<p>Report</p>','text/html'))
        self.assertEqual(self.assets.output_links('other',[{'role':'assistant','text':'[Open]('+str(path)+')'}]),[])
        with self.assertRaises(KeyError):self.assets.read('other','output',token)
        path.unlink();path.symlink_to(self.history.state)
        with self.assertRaises(OSError):self.assets.read(CHAT,'output',token)

    def test_native_generated_image_is_positioned_in_chat_and_fetched_separately(self):
        record={'type':'imageGeneration','status':'completed','result':self.encoded}
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',(CHAT,'img','imageGeneration',json.dumps(record),100,None,None,22))
        message=self.history.read_thread(CHAT)['messages'][-1]
        self.assertIn('/generated/img',message['text']);self.assertNotIn(self.encoded,str(message))
        self.assertEqual(self.assets.read(CHAT,'generated','img'),(self.image,'image/png'))
        with self.assertRaises(KeyError):self.assets.read('other','generated','img')

    def test_browser_snapshot_and_user_input_only_expose_recorded_raster_data(self):
        src='data:image/png;base64,'+self.encoded
        with closing(sqlite3.connect(self.history.state)) as db,db:
            db.execute('create table thread_attachments(id,thread_id,attachment_type,payload,created_at)')
            db.execute('insert into thread_attachments values(?,?,?,?,?)',('preview',CHAT,'browser_preview',json.dumps({'screenshotUrl':src}),1))
        with closing(sqlite3.connect(self.history.history)) as db,db:
            db.execute('insert into thread_items values(?,?,?,?,?,?,?,?)',(CHAT,'input','userMessage',json.dumps({'content':[{'type':'image','image_url':src}]}),100,None,None,22))
        self.assertEqual(self.assets.listing(CHAT)[0]['kind'],'image')
        self.assertEqual(self.assets.read(CHAT,'preview','preview'),(self.image,'image/png'))
        self.assertEqual(self.assets.read(CHAT,'input','input',0),(self.image,'image/png'))
        self.assertTrue(self.history.read_thread(CHAT)['messages'][-1]['photos'])
        for value in ('http://localhost/','data:image/svg+xml;base64,PHN2Zz4='):
            with self.assertRaises(KeyError):photo(value)

class CatalogPerformanceTests(unittest.TestCase):
    def test_recent_page_bounds_projection_and_legacy_catalog_keeps_older_chats(self):
        with tempfile.TemporaryDirectory() as temp:
            h=make_history(Path(temp))
            recent=h.list_threads(limit=1)
            self.assertEqual(len(recent),1)
            self.assertIn(recent[0]['id'],[item['id'] for item in h.list_threads(include_archived=True,include_children=True)])
