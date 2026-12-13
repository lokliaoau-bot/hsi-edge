"""Preflight tests use fabricated Git responses, never fetch market data."""
import hashlib

import pytest

from edge import h07_preflight as p

SHA='a'*40
REGISTERED=('\n'.join(p.REQUIRED)+'\n').encode('utf-8')


def make_local(root, content=REGISTERED):
    f=root/p.REGISTRATION
    f.parent.mkdir(parents=True,exist_ok=True)
    f.write_bytes(content)


def mocked_git(monkeypatch, *, registration=REGISTERED, advertised=None):
    calls=[]
    def git(root,*args):
        calls.append(args)
        if args[0]=='ls-remote':
            return advertised if advertised is not None else (SHA+'\trefs/heads/main\n').encode()
        assert args==('show',f'{SHA}:{p.REGISTRATION}')
        return registration
    monkeypatch.setattr(p,'_git',git)
    return calls


def test_preflight_pins_remote_main_and_exact_registration(monkeypatch,tmp_path):
    make_local(tmp_path)
    calls=mocked_git(monkeypatch)
    r=p.verify_main_registration(tmp_path)
    assert r['main_sha']==SHA
    assert r['registration_sha256']==hashlib.sha256(REGISTERED).hexdigest()
    assert r['registration_verified'] and not r['real_experiment_authorized']
    assert calls==[('ls-remote','--exit-code','origin','refs/heads/main'),
                   ('show',f'{SHA}:{p.REGISTRATION}')]


def test_preregistration_only_on_local_branch_is_refused(monkeypatch,tmp_path):
    make_local(tmp_path)
    mocked_git(monkeypatch,registration='旧版，没有补充协议'.encode())
    with pytest.raises(ValueError,match='not registered'):
        p.verify_main_registration(tmp_path)


def test_changed_local_registration_is_refused(monkeypatch,tmp_path):
    make_local(tmp_path,REGISTERED+b'changed')
    mocked_git(monkeypatch)
    with pytest.raises(ValueError,match='differs'):
        p.verify_main_registration(tmp_path)


def test_missing_local_registration_is_refused(monkeypatch,tmp_path):
    mocked_git(monkeypatch)
    with pytest.raises(ValueError,match='unavailable'):
        p.verify_main_registration(tmp_path)


@pytest.mark.parametrize('advertised',[b'',b'not a sha',
    ((SHA+'\trefs/heads/main\n')*2).encode()])
def test_ambiguous_remote_reference_is_refused(monkeypatch,tmp_path,advertised):
    make_local(tmp_path)
    mocked_git(monkeypatch,advertised=advertised)
    with pytest.raises(ValueError,match='ambiguous'):
        p.verify_main_registration(tmp_path)


def test_git_failure_fails_closed(monkeypatch,tmp_path):
    import subprocess
    def run(*args,**kwargs):
        raise subprocess.TimeoutExpired('git',30)
    monkeypatch.setattr(p.subprocess,'run',run)
    with pytest.raises(ValueError,match='real experiment blocked'):
        p.verify_main_registration(tmp_path)
