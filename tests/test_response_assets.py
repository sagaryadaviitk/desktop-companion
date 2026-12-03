from contextlib import closing
import base64
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from response_assets import ResponseAssets, photo
from tests.test_companion import make_history, CHAT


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

    def test_pack_report_shares_only_selected_resources_and_retains_filename(self):
        page=self.root/'My report.html'
        resources=self.root/'static'
        resources.mkdir()
        page.write_text('<!doctype html>\n<button>Check</button><link rel="stylesheet" href="static/style.css"><img src="static/pixel.png"><script src="static/code.js"></script>')
        (resources/'style.css').write_text('body{background:url("pixel.png")}')
        (resources/'code.js').write_text('document.title="checked"')
        (resources/'pixel.png').write_bytes(self.image)
        url=self.assets.publish(CHAT,page,resources=['static/style.css','static/code.js','static/pixel.png'])
        packaged,mime,name=self.assets.response(CHAT,'shared',url.split('/')[-1])
        self.assertEqual((mime,name),('text/html','My report.html'))
        self.assertIn(b'data:text/javascript;base64,'+base64.b64encode(b'document.title="checked"'),packaged)
        decoded_css=base64.b64decode(packaged.split(b'data:text/css;base64,')[1].split(b'"')[0])
        self.assertIn(base64.b64encode(self.image),decoded_css)
        self.assertIn(b'<button>Check</button>',packaged)
        with self.assertRaisesRegex(ValueError,'Missing report resource'):
            self.assets.publish(CHAT,page,resources=['static/code.js'])
        self.assertEqual(self.assets.response(CHAT,'shared',url.split('/')[-1])[0],packaged)

    def test_report_resource_bounds_and_explicit_file_selection(self):
        from report_assets import pack_report
        page=self.root/'a.html'
        page.write_text('<img src="large.png">')
        (self.root/'large.png').write_bytes(b'x'*40)
        (self.root/'link.png').symlink_to(self.root/'large.png')
        with self.assertRaisesRegex(ValueError,'size limit'):
            pack_report(page.read_bytes(),page,['large.png'],62)
        for name in ('link.png','../outside.png','unknown.png'):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'inside the report folder'):
                pack_report(page.read_bytes(),page,[name],1024)
        path=self.root/'Notes.zip';path.write_bytes(b'123')
        with self.assertRaisesRegex(ValueError,'Only an HTML report'):
            self.assets.publish(CHAT,path,resources=['large.png'])
        self.assertEqual(self.assets.response(CHAT,'shared',self.assets.publish(CHAT,path).split('/')[-1]),(b'123','application/zip','Notes.zip'))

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
        self.assertEqual(self.assets.listing(CHAT),[])
        with self.assertRaises(KeyError):self.assets.read(CHAT,'preview','preview')
        self.assertEqual(self.assets.read(CHAT,'input','input',0),(self.image,'image/png'))
        self.assertTrue(self.history.read_thread(CHAT)['messages'][-1]['photos'])
        for value in ('http://localhost/','data:image/svg+xml;base64,PHN2Zz4='):
            with self.assertRaises(KeyError):photo(value)

    def test_clipboard_attachment_is_scoped_by_thread_item_and_part_and_refuses_symlinks(self):
        path=self.root/'picture.png';path.write_bytes(self.image)
        with closing(sqlite3.connect(self.history.history)) as db,db:
            content={'content':[{'type':'text','text':'a graph'},{'type':'localImage','path':str(path)}]}
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',(CHAT,'paste','userMessage',json.dumps(content),100,None,None,55))
        msg=next(m for m in self.history.read_thread(CHAT)['messages'] if m['id']=='paste')
        self.assertEqual(msg['photos'][0]['url'],f'/api/response/{CHAT}/input/paste/1')
        self.assertEqual(self.assets.read(CHAT,'input','paste',1),(self.image,'image/png'))
        with self.assertRaises(KeyError):self.assets.read('other','input','paste',1)
        with self.assertRaises(KeyError):self.assets.read(CHAT,'input','paste',0)
        path.write_text('not an image')
        with self.assertRaises(KeyError):self.assets.read(CHAT,'input','paste',1)
        path.unlink();path.symlink_to(self.history.state)
        with self.assertRaises(OSError):self.assets.read(CHAT,'input','paste',1)

    def test_browser_directive_skipped_in_both_preview_and_messages_preserving_literal_examples(self):
        directive='::browser-complete{title="Checked files"}'
        def put(db,key,text,phase,ordinal):
            value=json.dumps({'text':text,'phase':phase})
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',(CHAT,key,'agentMessage',value,100,None,None,ordinal))
        with closing(sqlite3.connect(self.history.history)) as db,db:
            put(db,'visible','The report is ready.','commentary',51);put(db,'ui',directive,'commentary',52)
        view=self.history.read_thread(CHAT)
        self.assertFalse(any(m['id']=='ui' for m in view['messages']));self.assertEqual(view['preview'],'The report is ready.')
        self.assertEqual(self.history.public_text('agentMessage',{'text':'```\n'+directive+'\n```','phase':'final_answer'}),'```\n'+directive+'\n```')

    def test_commands_cannot_push_recorded_patch_out_of_changes(self):
        with closing(sqlite3.connect(self.history.history)) as db,db:
            patch=json.dumps({'status':'completed','changes':[{'path':'chart.py','diff':'+plot()'}]})
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',(CHAT,'patch','fileChange',patch,10,None,None,20))
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?)',[(CHAT,str(i),'commandExecution','{}',100,None,None,i) for i in range(22,172)])
        data=self.history.read_thread(CHAT)
        self.assertEqual(data['changes'][0]['path'],'chart.py');self.assertEqual(data['activity'],[])

class CatalogPerformanceTests(unittest.TestCase):
    def test_recent_page_bounds_projection_and_legacy_catalog_keeps_older_chats(self):
        with tempfile.TemporaryDirectory() as temp:
            h=make_history(Path(temp))
            recent=h.list_threads(limit=1)
            self.assertEqual(len(recent),1)
            self.assertIn(recent[0]['id'],[item['id'] for item in h.list_threads(include_archived=True,include_children=True)])
