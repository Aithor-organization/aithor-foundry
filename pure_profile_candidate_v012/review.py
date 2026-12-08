"""Review-only CLI. No apply/export/production admission operation."""
import argparse,difflib,json,os,stat,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).absolute().parent))
from profile import Unavailable,compare,digest,canonical,LIMITS

def no_link(path):
    for part in (path,*path.parents):
        s=part.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:raise Unavailable('LINK_OR_REPARSE_PATH')

def read_regular(path,limit):
    p=Path(os.path.abspath(path));no_link(p);before=p.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size>limit:raise Unavailable('INPUT_FILE_TYPE_OR_BUDGET')
    flags=os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)
    with os.fdopen(os.open(p,flags),'rb') as f:
        opened=os.fstat(f.fileno());data=f.read(limit+1);after=os.fstat(f.fileno())
    now=p.lstat();no_link(p)
    def binding(s):return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
    if len(data)>limit or binding(before)!=binding(opened) or binding(opened)!=binding(after) or binding(now)!=binding(before):raise Unavailable('INPUT_CHANGED_OR_BUDGET')
    return data

def strict_json(raw):
    def pairs(items):
        d={}
        for k,v in items:
            if k in d:raise Unavailable('DUPLICATE_JSON_FIELD')
            d[k]=v
        return d
    def invalid(value):raise Unavailable('NONFINITE_JSON')
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid)

def main(argv=None):
    parser=argparse.ArgumentParser(description='Bounded pure-function fixture review; no apply or approval')
    for name in ('baseline','candidate','fixtures','output'):parser.add_argument('--'+name,required=True)
    args=parser.parse_args(argv)
    try:
        old=read_regular(args.baseline,LIMITS['source_bytes']);new=read_regular(args.candidate,LIMITS['source_bytes'])
        fixtures=strict_json(read_regular(args.fixtures,4*1024*1024))
        report=compare(old,new,fixtures)
        report['diff']=''.join(difflib.unified_diff(old.decode('utf-8').splitlines(True),new.decode('utf-8').splitlines(True),fromfile='baseline/agent.py',tofile='candidate/agent.py'))
        report['evaluator_sha256']=digest(Path(__file__).with_name('profile.py').read_bytes())
        # Digest binds bytes; it is expressly not an approval signature.
        packet={'report':report,'report_sha256':digest(canonical(report)),'authority':'checksum only; cannot grant production approval'}
        output=Path(os.path.abspath(args.output));no_link(output.parent)
        with output.open('x',encoding='utf-8') as f:json.dump(packet,f,ensure_ascii=False,indent=2)
        print(json.dumps({'status':report['status'],'cases':len(report['cases']),'approval_granted':False,'production_apply':False}))
        return 0 if report['status']=='FIXTURE_EQUIVALENT' else 2
    except (Unavailable,OSError,ValueError,TypeError,RecursionError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc),'approval_granted':False,'production_apply':False}));return 3

if __name__=='__main__':raise SystemExit(main())
