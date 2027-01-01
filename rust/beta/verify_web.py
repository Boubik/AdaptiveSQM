"""CI only. Compare the archived web deployment and rollback to Git objects."""
import hashlib
import io
import subprocess
import tarfile
import tempfile
from pathlib import Path
from package import stage_overview, stage_five

from manage import HERE, ROOT, KIT, SECOND, REV, THIRD, THIRD_REV, FOURTH, FOURTH_REV, FIFTH, FIFTH_REV, FIFTH_PEM, SIXTH_PEM, SEVENTH_PEM, EIGHTH_PEM, NINTH_PEM, TENTH_PEM, ELEVENTH_PEM, TWELFTH_PEM, THIRTEENTH_PEM, PLUGIN, require

RC40 = 'c98136405703e1143b73c82d2af09733ad257f20'
BASE = 'contrib/opnsense/'
VIEWS = BASE+'mvc/app/views/OPNsense/AdaptiveSQM/'


def git(rev, path):
    return subprocess.check_output(['git','show',rev+':'+path],cwd=ROOT)


def read(name, digest, prefix):
    raw = (HERE/'download'/name).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==digest,'Unexpected archive')
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        return {item.name[len(prefix):]:archive.extractfile(item).read()
                for item in archive if item.isfile() and item.name.startswith(prefix)}


def verify_signature(number, pin):
    folder=HERE/'download'
    archive=folder/f'AdaptiveSQM-Beta{number}-lab.tar.gz'
    sig=folder/f'Beta{number}-lab.sig'
    pem=folder/f'Beta{number}-lab.pem'
    def valid(src,signature,key):
        return subprocess.run(['/bin/sh',HERE/'verify_lab.sh',src,signature,key,pin],
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
    require(valid(archive,sig,pem),f'Invalid Beta {number} lab signature')
    with tempfile.TemporaryDirectory() as work:
        changed=Path(work)/'changed'
        changed.write_bytes(archive.read_bytes()+b'x')
        require(not valid(changed,sig,pem),'Modified archive accepted')
        require(not valid(archive,folder/f'Beta{number-1}-lab.sig',pem),'Wrong signature accepted')
        # A second valid package must still be rejected by the key pin.
        require(not valid(folder/f'AdaptiveSQM-Beta{number-1}-lab.tar.gz',folder/f'Beta{number-1}-lab.sig',
                          folder/f'Beta{number-1}-lab.pem'),'Wrong signing key accepted')


def verify():
    verify_signature(5,FIFTH_PEM)
    verify_signature(6,SIXTH_PEM)
    verify_signature(7,SEVENTH_PEM)
    verify_signature(8,EIGHTH_PEM)
    verify_signature(9,NINTH_PEM)
    verify_signature(10,TENTH_PEM)
    verify_signature(11,ELEVENTH_PEM)
    verify_signature(12,TWELFTH_PEM)
    verify_signature(13,THIRTEENTH_PEM)
    first = read('ASQM-switch.tar.gz',KIT,'ASQM-switch/AdaptiveSQM-Beta/')
    web = read('Beta2-editor.tar.gz',SECOND,'AdaptiveSQM-Beta/')
    third = read('AdaptiveSQM-Beta3-lab.tar.gz',THIRD,'AdaptiveSQM-Beta/')
    fourth = read('AdaptiveSQM-Beta4-lab.tar.gz',FOURTH,'AdaptiveSQM-Beta/')
    fifth = read('AdaptiveSQM-Beta5-lab.tar.gz',FIFTH,'AdaptiveSQM-Beta/')
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp)/'index.volt'
        index.write_bytes(git(FOURTH_REV,VIEWS+'index.volt'))
        stage_overview(index,git(FOURTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==fourth[VIEWS+'index.volt'],'Beta 4 staged Overview mismatch')
        index.write_bytes(git(FIFTH_REV,VIEWS+'index.volt'))
        stage_five(index,git(FIFTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==fifth[VIEWS+'index.volt'],'Beta 5 staged Overview mismatch')
    require(fifth['overview.py']==git(FIFTH_REV,'overview.py').replace(
        b'BETA_BUILD = None',f'BETA_BUILD = "{FIFTH_REV[:12]}"'.encode()),'Beta 5 build marker mismatch')
    require(fifth['management.py']==fourth['management.py'].replace(
        FOURTH_REV.encode(),FIFTH_REV.encode()),'Beta 5 editor mismatch')
    for src in ('adaptive_sqm.py','contrib/experimental/native_counter_source.py',
                'contrib/experimental/worker_runtime.py','contrib/experimental/session_lifecycle.py'):
        require(fifth[src]==git(FIFTH_REV,src),'Beta 5 source mismatch '+src)
        require(fourth[src]==git(FOURTH_REV,src),'Beta 4 source mismatch '+src)
    for src,n in (('management.py',40),('overview.py',12)):
        expected = third[src].replace(THIRD_REV[:n].encode(), FOURTH_REV[:n].encode())
        require(fourth[src]==expected,'Beta 4 bridge mismatch '+src)
    paths = set(subprocess.check_output(['git','ls-tree','-r','--name-only',RC40,BASE],
                                       cwd=ROOT,text=True).splitlines())
    for source in (first,web,third,fourth,fifth):
        require(paths=={p for p in source if p.startswith(BASE)},'Changed web inventory')
    require({BASE+k for k in PLUGIN}=={VIEWS+'index.volt',VIEWS+'settings.volt'},
            'Unexpected plugin inventory')
    for key,(path,digest) in PLUGIN.items():
        require(hashlib.sha256(path.read_bytes()).hexdigest()==digest,'Plugin mismatch '+key)
    for path in paths:
        original = web['rust/beta/rc40-index.volt'] if path==VIEWS+'index.volt' else first[path]
        require(original==git(RC40,path),'Rollback mismatch '+path)
        src = 'rust/beta/settings.volt' if path==VIEWS+'settings.volt' else path
        require(web[path]==git(REV,src),'Web build mismatch '+path)
        staged = git(THIRD_REV,src)
        if path==VIEWS+'index.volt':
            staged = staged.replace('AdaptiveSQM · Beta 2'.encode(),'AdaptiveSQM · Beta 3 lab'.encode())
        if path==VIEWS+'settings.volt':
            staged = staged.replace('Beta 2 · Isolated'.encode(),'Beta 3 lab · Isolated'.encode()).replace(
                b'clean && r.beta_editor!==false',b'clean && r.beta_editor===true && r.pending_edit===false')
        require(third[path]==staged,'Beta 3 web build mismatch '+path)
        if path!=VIEWS+'index.volt':
            require(fourth[path]==staged.replace(b'Beta 3 lab',b'Beta 4 lab'),'Unexpected Beta 4 view '+path)
            expected=fourth[path].replace(b'Beta 4 lab',b'Beta 5 lab')
            if path==VIEWS+'logs.volt':
                expected=expected.replace(b'"Last recorded broker fault ("+relation+")"',
                    b'(last.matches_reported_session===false?"Historical broker fault":"Last recorded broker fault")+" ("+relation+")"')
            require(fifth[path]==expected,'Unexpected Beta 5 view '+path)
        if path not in (VIEWS+'index.volt',VIEWS+'settings.volt'):
            require(original==web[path]==third[path],'Requires separate activation review '+path)
    require(web['management.py']==git(REV,'management.py').replace(
        b'BETA_SERVICE = False',b'BETA_SERVICE = True').replace(
        b'BETA_REVISION = None',f'BETA_REVISION = "{REV}"'.encode()),'Management bridge mismatch')
    require(web['overview.py']==git(REV,'overview.py').replace(
        b'BETA_BUILD = None',f'BETA_BUILD = "{REV[:12]}"'.encode()),'Build marker mismatch')
    require(third['management.py']==git(THIRD_REV,'management.py').replace(
        b'BETA_SERVICE = False',b'BETA_SERVICE = True').replace(
        b'BETA_REVISION = None',f'BETA_REVISION = "{THIRD_REV}"'.encode()),'Beta 3 bridge mismatch')
    require(third['overview.py']==git(THIRD_REV,'overview.py').replace(
        b'BETA_BUILD = None',f'BETA_BUILD = "{THIRD_REV[:12]}"'.encode()),'Beta 3 build marker mismatch')
    for name in ('regulation_cycle.py','session_lifecycle.py'):
        path = 'contrib/experimental/'+name
        require(third[path]==git(THIRD_REV,path),'Beta 3 WAN recovery mismatch '+name)
    print(f'Verified {len(paths)} UI files across RC40 and Betas 2–5, management, build IDs and WAN recovery')


if __name__=='__main__':
    verify()
    import manage
    from test_status import check as check_status
    check_status()
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_sixteenth(Path(work))
        manage.offline_sixteen(tree,'selftest16')
        from package import stage_sixteen
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.SIXTEENTH_REV,VIEWS+'index.volt'))
        stage_sixteen(index,git(manage.SIXTEENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 16 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_echo','native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.SIXTEENTH_REV,path),'Beta 16 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_fifteenth(Path(work))
        manage.offline_fifteen(tree,'selftest15')
        from package import stage_fifteen
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.FIFTEENTH_REV,VIEWS+'index.volt'))
        stage_fifteen(index,git(manage.FIFTEENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 15 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_echo','native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.FIFTEENTH_REV,path),'Beta 15 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_fourteenth(Path(work))
        manage.offline_fourteen(tree,'selftest14')
        from package import stage_fourteen
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.FOURTEENTH_REV,VIEWS+'index.volt'))
        stage_fourteen(index,git(manage.FOURTEENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 14 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_echo','native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.FOURTEENTH_REV,path),'Beta 14 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_thirteenth(Path(work))
        manage.offline_thirteen(tree,'selftest13')
        from package import stage_thirteen
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.THIRTEENTH_REV,VIEWS+'index.volt'))
        stage_thirteen(index,git(manage.THIRTEENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 13 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_echo','native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.THIRTEENTH_REV,path),'Beta 13 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_twelfth(Path(work))
        manage.offline_twelve(tree,'selftest12')
        from package import stage_twelve
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.TWELFTH_REV,VIEWS+'index.volt'))
        stage_twelve(index,git(manage.TWELFTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 12 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.TWELFTH_REV,path),'Beta 12 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_eleventh(Path(work))
        manage.offline_eleven(tree,'selftest11')
        from package import stage_eleven
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.ELEVENTH_REV,VIEWS+'index.volt'))
        stage_eleven(index,git(manage.ELEVENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 11 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.ELEVENTH_REV,path),'Beta 11 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_tenth(Path(work))
        manage.offline_ten(tree,'selftest10')
        from package import stage_ten
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.TENTH_REV,VIEWS+'index.volt'))
        stage_ten(index,git(manage.TENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 10 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.TENTH_REV,path),'Beta 10 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_ninth(Path(work))
        manage.offline_nine(tree,'selftest9')
        from package import stage_nine
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.NINTH_REV,VIEWS+'index.volt'))
        stage_nine(index,git(manage.NINTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 9 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','trusted_measurements','broker_evidence','native_backend','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.NINTH_REV,path),'Beta 9 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_eighth(Path(work),True)
        manage.offline_eight(tree,'selftest8')
        from package import stage_eight
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.EIGHTH_REV,VIEWS+'index.volt'))
        stage_eight(index,git(manage.EIGHTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 8 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','isolated_telemetry')]:
            require((tree/path).read_bytes()==git(manage.EIGHTH_REV,path),'Beta 8 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_seventh(Path(work),True)
        manage.offline_seven(tree,'selftest7')
        from package import stage_seven
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.SEVENTH_REV,VIEWS+'index.volt'))
        stage_seven(index,git(manage.SEVENTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 7 view drift')
        for path in ['adaptive_sqm.py','scripts/native_trial_report.py']+[
                'contrib/experimental/'+name+'.py' for name in
                ('native_light','supervised_runtime','trusted_measurements','regulation_cycle')]:
            require((tree/path).read_bytes()==git(manage.SEVENTH_REV,path),'Beta 7 core drift '+path)
    with tempfile.TemporaryDirectory() as work:
        tree=manage.load_sixth(Path(work),True)
        manage.offline_six(tree,'selftest6')
        prior=manage.load_fifth(Path(work),True)
        require((tree/'management.py').read_bytes()==(prior/'management.py').read_bytes().replace(
            FIFTH_REV.encode(),manage.SIXTH_REV.encode()),'Beta 6 editor mismatch')
        require((tree/'overview.py').read_bytes()==git(manage.SIXTH_REV,'overview.py').replace(
            b'BETA_BUILD = None',f'BETA_BUILD = "{manage.SIXTH_REV[:12]}"'.encode()),'Beta 6 build marker mismatch')
        for path in (prior/BASE).rglob('*'):
            if path.is_file() and path.relative_to(prior).as_posix()!=VIEWS+'index.volt':
                expected=path.read_bytes()
                if path.relative_to(prior).as_posix()==VIEWS+'settings.volt':
                    expected=expected.replace(b'Beta 5 lab',b'Beta 6 lab')
                require((tree/path.relative_to(prior)).read_bytes()==expected,'Beta 6 UI drift '+path.name)
        for name in ('native_light','supervised_runtime','trusted_measurements','regulation_cycle'):
            path='contrib/experimental/'+name+'.py'
            require((tree/path).read_bytes()==git(manage.SIXTH_REV,path),'Beta 6 core drift '+name)
        from package import stage_six
        index=Path(work)/'index.volt'
        index.write_bytes(git(manage.SIXTH_REV,VIEWS+'index.volt'))
        stage_six(index,git(manage.SIXTH_REV,'rust/beta/session-cost.js').decode())
        require(index.read_bytes()==(tree/VIEWS/'index.volt').read_bytes(),'Beta 6 view drift')
    subprocess.run([*manage.PYTHON,ROOT/'scripts/virtual_beta6_cost.py'],cwd=ROOT,check=True)
