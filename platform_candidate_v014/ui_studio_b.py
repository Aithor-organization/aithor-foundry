"""Actual mouse/keyboard B producer journey; no Studio UI claim."""
import argparse,json,uuid
from pathlib import Path
from .ui_acceptance import Journey,press
from .tests_studio_b import fixtures
from .dependencies import inventory,tree_digest,canonical
from . import studio_b

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);parser.add_argument('--language',choices=('ko','en'));parser.add_argument('--persona',choices=('beginner','expert'));args=parser.parse_args();root=Path(args.output).absolute();root.mkdir(exist_ok=False);results=[]
    for language in ((args.language,) if args.language else ('ko','en')):
        for persona in ((args.persona,) if args.persona else ('beginner','expert')):
            folder=root/(language+'-'+persona);folder.mkdir();source=fixtures(folder);before=tree_digest(inventory(source));j=Journey(folder);j.open(folder/'workspace')
            try:
                j.settings(language,persona)
                j.enter('source',str(source));j.click('inspect');j.settle();j.state('REVIEW_REQUIRED')
                visible=j.ui.text.get('1.0','end');assert 'upper/lower' in visible and 'behavior_changes' in visible and 'new length guard' in visible
                j.events.append({'assert':'conversion_supported_changed_unsupported_visible_before_mode_selection'})
                assert j.ui.mode.get()=='B'  # chosen by the input
                j.click('approve');j.settle();j.state('REVIEW_REQUIRED')  # no tick, no approval
                j.approve()
                out=folder/'package';j.enter('destination',str(out));j.click('export');j.settle();assert out.is_dir();files=inventory(out);proof=studio_b.verify_package(files)
                assert j.ui.widgets['export'].winfo_manager()=='' # an exported job offers no second export
                assert inventory(out)==files;assert tree_digest(inventory(source))==before
                manifest=json.loads(files['manifest.json']);results.append({'language':language,'persona':persona,'status':'PASS_ACTUAL_B_PRODUCER_UI','actions':j.events,'package_path':str(out),'version':manifest['manifest']['version'],'package_sha256':manifest['sha256'],'tree_sha256':tree_digest(files),'verification':proof,'source_unchanged':True,'Studio_UI_import':'NOT_RUN','consumer_approval_transferred':False})
            finally:j.close_window()
    (root/'RESULTS.json').write_bytes(canonical(results));print(json.dumps({'families':len(results),'status':'PASS_ACTUAL_B_PRODUCER_UI','Studio_UI_import':'NOT_RUN'}))
if __name__=='__main__':main()
