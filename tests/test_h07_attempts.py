from concurrent.futures import ThreadPoolExecutor
import pytest
from edge.h07_attempts import reserve_demo, finish_demo, read_demo


def reserve(path,**kw):
    args=dict(variant='E02a',manifest_hash='a'*64,development_passed=True,mode='synthetic')
    args.update(kw)
    reserve_demo(path,**args)


def test_failed_attempt_cannot_be_reused(tmp_path):
    path=tmp_path/'demo.db'
    reserve(path)
    finish_demo(path,manifest_hash='a'*64,success=False)
    assert read_demo(path)['status']=='FAILED'
    with pytest.raises(ValueError,match='consumed'):
        reserve(path,variant='E02b')
    with pytest.raises(ValueError,match='unfinished'):
        finish_demo(path,manifest_hash='a'*64,success=True)


def test_crashed_reservation_remains_consumed(tmp_path):
    path=tmp_path/'demo.db'
    reserve(path)
    with pytest.raises(ValueError,match='consumed'):
        reserve(path)
    assert read_demo(path)['status']=='RESERVED'


def test_concurrent_reservation_only_one_wins(tmp_path):
    path=tmp_path/'demo.db'
    read_demo(path)
    def try_one(i):
        try:
            reserve(path)
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(try_one,range(4)))==1


@pytest.mark.parametrize('args',[dict(mode='live'),dict(development_passed=False),
                                 dict(variant='E99'),dict(manifest_hash='bad')])
def test_invalid_reservation_never_consumes_attempt(tmp_path,args):
    path=tmp_path/'demo.db'
    with pytest.raises(ValueError):
        reserve(path,**args)
    assert read_demo(path) is None
