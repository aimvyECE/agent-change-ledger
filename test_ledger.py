import json, stat, tempfile, unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import ledger
from propose import prompt

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); (self.root/'a.txt').write_bytes(b'old\n')
    def plan(self,name='a.txt',content='new\n',sha='auto'):
        return {'version':1,'changes':[{'path':name,'content':content,'expected_sha256':ledger.digest(ledger.read(self.root/name)) if sha=='auto' else sha}]}
    def test_preview_no_write(self):
        self.assertIn('+new',ledger.preview(self.root,self.plan())); self.assertEqual((self.root/'a.txt').read_text(),'old\n'); self.assertFalse((self.root/'.ledger').exists())
    def test_apply_undo(self):
        j=ledger.apply(self.root,self.plan()); self.assertEqual((self.root/'a.txt').read_text(),'new\n'); ledger.undo(self.root,j); self.assertEqual((self.root/'a.txt').read_text(),'old\n')
    def test_create_undo(self):
        j=ledger.apply(self.root,self.plan('dir/b.txt')); ledger.undo(self.root,j); self.assertFalse((self.root/'dir/b.txt').exists())
    def test_delete_undo(self):
        j=ledger.apply(self.root,self.plan(content=None)); self.assertFalse((self.root/'a.txt').exists()); ledger.undo(self.root,j); self.assertEqual((self.root/'a.txt').read_text(),'old\n')
    def test_stale(self):
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,self.plan(sha='bad'))
    def test_undo_human_edit(self):
        j=ledger.apply(self.root,self.plan()); (self.root/'a.txt').write_text('human')
        with self.assertRaises(ledger.Conflict): ledger.undo(self.root,j)
        self.assertEqual((self.root/'a.txt').read_text(),'human')
    def test_paths(self):
        for name in ['../escape','/tmp/escape','.ledger/secret']:
            with self.subTest(name=name), self.assertRaises(ledger.Conflict): ledger.inspect(self.root,self.plan(name,sha=None))
    def test_nonportable_paths(self):
        for name in [
            "", ".", "a/../b", "/a", "C:/file", "C:file",
            "dir//name", "dir/", "dir/./name", "file. ", "dir./x",
            "dir\\file", "\\\\server\\share", "file:stream", "x?y", "x\x00y",
            ".LEDGER/lock", ".ledger./lock", ".git/config", "repo/.GIT/hooks/pre-commit",
            "CON", "aux.txt", "NUL .txt", "COM1.log", "LPT².log", "CONIN$",
        ]:
            with self.subTest(name=name), self.assertRaises(ledger.Conflict):
                ledger.inspect(self.root,self.plan(name,sha=None))
        self.assertFalse((self.root/'.ledger').exists())

    def test_portable_names(self):
        j=ledger.apply(self.root,self.plan("dossier été/résumé.txt"))
        self.assertEqual((self.root/"dossier été/résumé.txt").read_bytes(),b"new\n")
        ledger.undo(self.root,j)
        self.assertFalse((self.root/"dossier été/résumé.txt").exists())

    def test_case_colliding_paths_rejected_before_write(self):
        p=self.plan("new.txt",sha=None)
        p['changes']+=self.plan("NEW.txt",sha=None)['changes']
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,p)
        self.assertFalse((self.root/"new.txt").exists())
        self.assertFalse((self.root/".ledger").exists())

    def test_nested_file_directory_conflicts_rejected_before_write(self):
        for paths in [("folder", "folder/child.txt"),
                      ("folder/child.txt", "folder"),
                      ("FOLDER/child.txt", "folder")]:
            with self.subTest(paths=paths):
                plan = self.plan(paths[0], sha=None)
                plan['changes'] += self.plan(paths[1], sha=None)['changes']
                with self.assertRaises(ledger.Conflict): ledger.preview(self.root, plan)
                with self.assertRaises(ledger.Conflict): ledger.apply(self.root, plan)
                self.assertFalse((self.root/'folder').exists())
                self.assertFalse((self.root/'FOLDER').exists())
                self.assertFalse((self.root/'.ledger').exists())

    def test_directory_case_alias_rejected(self):
        plan = self.plan("Folder/one.txt", sha=None)
        plan['changes'] += self.plan("folder/two.txt", sha=None)['changes']
        with self.assertRaises(ledger.Conflict): ledger.preview(self.root, plan)
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root, plan)
        self.assertFalse((self.root/'.ledger').exists())

    def test_shared_directory_is_allowed(self):
        plan = self.plan("Folder/one.txt", sha=None)
        plan['changes'] += self.plan("Folder/two.txt", sha=None)['changes']
        self.assertIn('Folder/two.txt', ledger.preview(self.root, plan))
        journal = ledger.apply(self.root, plan)
        self.assertEqual((self.root/'Folder/one.txt').read_bytes(), b'new\n')
        self.assertEqual((self.root/'Folder/two.txt').read_bytes(), b'new\n')
        ledger.undo(self.root, journal)
        self.assertFalse((self.root/'Folder/one.txt').exists())
        self.assertFalse((self.root/'Folder/two.txt').exists())

    def test_existing_file_ancestor_rejected(self):
        plan = self.plan("a.txt/child.txt", sha=None)
        with self.assertRaises(ledger.Conflict): ledger.preview(self.root, plan)
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root, plan)
        self.assertEqual((self.root/'a.txt').read_bytes(), b'old\n')
        self.assertFalse((self.root/'.ledger').exists())

    def test_detect_reparse_attribute(self):
        record=SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, 'lstat', return_value=record):
            self.assertTrue(ledger.link_or_reparse(self.root/'junction'))
            with self.assertRaises(ledger.Conflict):
                ledger.target(self.root,'junction/file.txt')

    def test_protected_metadata_unchanged(self):
        (self.root/'.git').mkdir()
        config=self.root/'.git/config'
        config.write_bytes(b'original')
        p=self.plan()
        p['changes']+=self.plan('.git/config')['changes']
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,p)
        self.assertEqual(config.read_bytes(),b'original')
        self.assertEqual((self.root/'a.txt').read_bytes(),b'old\n')
        self.assertFalse((self.root/'.ledger').exists())

    def make_symlink(self, link, target, directory=False):
        try: link.symlink_to(target,target_is_directory=directory)
        except (OSError, NotImplementedError) as exc: self.skipTest(f'Symlink unavailable: {exc}')
    def test_symlink(self):
        self.make_symlink(self.root/'link',self.root/'a.txt')
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,self.plan('link'))
    def test_symlink_directory(self):
        self.make_symlink(self.root/'link',self.root,True)
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,self.plan('link/a.txt'))
    def test_journal_symlink(self):
        self.make_symlink(self.root/'.ledger',self.root,True)
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,self.plan())
    def test_duplicate(self):
        p=self.plan(); p['changes']*=2
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,p)
    def test_missing_content(self):
        p=self.plan(); del p['changes'][0]['content']
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,p)
    def test_bad_version(self):
        p=self.plan(); p['version']=2
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,p)
    def test_large(self):
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,self.plan(content='a'*1000001))
    def test_binary(self):
        (self.root/'a.txt').write_bytes(b'\xff')
        with self.assertRaises(ledger.Conflict): ledger.inspect(self.root,self.plan())
    def test_lock(self):
        (self.root/'.ledger').mkdir(); (self.root/'.ledger/lock').touch()
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,self.plan())
    def test_batch_preflight(self):
        p=self.plan(); p['changes']+=self.plan('b.txt',sha='bad')['changes']
        with self.assertRaises(ledger.Conflict): ledger.apply(self.root,p)
        self.assertEqual((self.root/'a.txt').read_text(),'old\n')
    def test_rollback_on_failure(self):
        p=self.plan(); p['changes']+=self.plan('b.txt')['changes']; orig=ledger.atomic
        def fault(path,content):
            if path.name=='b.txt': raise OSError('simulated disk failure')
            return orig(path,content)
        with patch('ledger.atomic',side_effect=fault), self.assertRaises(OSError): ledger.apply(self.root,p)
        self.assertEqual((self.root/'a.txt').read_text(),'old\n')
    def test_prompt_explicit_files(self):
        (self.root/'private.txt').write_text('not included')
        text=prompt(self.root,['a.txt'],'Rewrite')
        self.assertNotIn('not included',text); self.assertIn(ledger.digest(b'old\n'),text)
    def test_foreign_journal(self):
        with self.assertRaises(ledger.Conflict): ledger.undo(self.root,self.root/'outside.json')
    def test_double_undo(self):
        j=ledger.apply(self.root,self.plan()); ledger.undo(self.root,j)
        with self.assertRaises(ledger.Conflict): ledger.undo(self.root,j)

if __name__=='__main__': unittest.main()
