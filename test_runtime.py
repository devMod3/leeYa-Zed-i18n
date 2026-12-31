import os, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
with tempfile.TemporaryDirectory() as tmp:
    os.environ["LEEYA_HOME"]=tmp
    sys.path.insert(0,str(Path(__file__).resolve().parent/"runtime"))
    sys.modules.setdefault("edge_tts", types.ModuleType("edge_tts"))
    import control, engine, markup
    class NativeRuntime(unittest.TestCase):
        def test_markdown_preserves_utf16(self):
            text="# Título 😀\n**Hola** [mundo](https://ejemplo.com/😀)\n- Punto\n"
            spoken=engine.markdown_readable(text)
            self.assertEqual(markup.utf16_len(spoken), markup.utf16_len(text))
            for word in ("Título","Hola","mundo","Punto"):
                self.assertEqual(markup.utf16_len(spoken[:spoken.index(word)]),markup.utf16_len(text[:text.index(word)]))
        def test_repeated_words_and_emoji(self):
            content="😀 Hola hola"
            meta={"offset":5,"text":content,"marks":[{"start":0,"text":"Hola"},{"start":1,"text":"hola"}]}
            self.assertEqual(control.caption_at(meta,0.5)["range_utf16"],[8,12])
            self.assertEqual(control.caption_at(meta,1.1)["range_utf16"],[13,17])
        def test_transformed(self):
            meta={"offset":8,"text":"ONU","transformed":True,"marks":[{"start":0,"text":"Organización"}]}
            self.assertEqual(control.caption_at(meta,0)["range_utf16"],[8,11])
        def test_unmatched_not_guessed(self):
            meta={"offset":3,"text":"Hola","marks":[{"start":0,"text":"hello"}]}
            self.assertIsNone(control.caption_at(meta,0)["range_utf16"])
        def test_large_snapshot(self):
            requests=control.ROOT/"requests";requests.mkdir(exist_ok=True)
            source=requests/"1234-abcd.txt"; content=("Hola 😀\r\n"*270000).__str__()
            source.write_bytes(content.encode())
            ctl=control.Controller()
            fake=types.SimpleNamespace(poll=lambda:0)
            with patch.object(control.subprocess,"Popen",return_value=fake):
                ctl.start({"native_text_file":str(source),"source_id":"test"})
                self.assertEqual((ctl.session/"source.txt").read_bytes(),source.read_bytes())
                self.assertEqual(ctl.state()["source_id"],"test")
                ctl.stop()
        def test_refuse_other_file(self):
            file=control.ROOT/"other.txt";file.write_text("No")
            with self.assertRaises(ValueError): control.Controller().start({"native_text_file":str(file)})
    if __name__=="__main__": unittest.main(verbosity=2)
