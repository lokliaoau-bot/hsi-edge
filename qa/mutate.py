"""Mutation check: plant one error at a time and see whether a test notices it.

    python -m pytest -q --cov=edge --cov=build_site --cov-context=test --junitxml=junit.xml      # which test runs which line
    git clone . /tmp/tree                                                                        # the errors go in there
    python qa/mutate.py run --tree /tmp/tree --coverage .coverage --junit junit.xml --out result.jsonl \
        --sample 40 edge/strategy.py edge/backtest.py 'build_site.py:release_problem,follow_up' web/mobile.html
    python qa/mutate.py report result.jsonl

A Python error is judged by the tests that run its line, an error in the page's script by every test that runs the page:
first the quick ones and those that noticed other errors, up to --budget seconds. `run --again result.jsonl --budget 999`
gives the survivors all of them. Needs pytest-cov and node; not part of the test suite.
"""
import argparse
import ast
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

SWAP = {ast.Lt: ('<', ['<=', '>']), ast.LtE: ('<=', ['<', '>=']), ast.Gt: ('>', ['>=', '<']), ast.GtE: ('>=', ['>', '<=']),
        ast.Eq: ('==', ['!=']), ast.NotEq: ('!=', ['==']), ast.In: ('in', ['not in']), ast.NotIn: ('not in', ['in']),
        ast.Is: ('is', ['is not']), ast.IsNot: ('is not', ['is']), ast.And: ('and', ['or']), ast.Or: ('or', ['and']),
        ast.Add: ('+', ['-']), ast.Sub: ('-', ['+']), ast.Mult: ('*', ['/']), ast.Div: ('/', ['*']), ast.FloorDiv: ('//', ['/']),
        ast.Mod: ('%', ['*']), ast.BitAnd: ('&', ['|']), ast.BitOr: ('|', ['&'])}
CALLS = {'min': 'max', 'max': 'min', 'any': 'all', 'all': 'any', 'lt': 'le', 'le': 'lt', 'gt': 'ge', 'ge': 'gt', 'eq': 'ne', 'ne': 'eq',
         'floor': 'ceil', 'ceil': 'floor', 'cummax': 'cummin', 'first': 'last', 'last': 'first'}
JS_SITES = r"""
const acorn=require('internal/deps/acorn/acorn/dist/acorn'),src=require('fs').readFileSync(0,'utf8'),out=[];
const swap={'<':['<=','>'],'<=':['<','>='],'>':['>=','<'],'>=':['>','<='],'===':['!=='],'!==':['==='],'==':['!='],'!=':['=='],'&&':['||'],'||':['&&'],
 '??':['&&'],'+':['-'],'-':['+'],'*':['/'],'/':['*']};
const text=n=>n&&(n.type==='TemplateLiteral'||n.type==='Literal'&&typeof n.value==='string'||n.type==='BinaryExpression'&&n.operator==='+'&&(text(n.left)||text(n.right)));
function walk(n,fn){if(!n||typeof n.type!=='string')return;
 if(n.type==='FunctionDeclaration')fn=n.id.name;
 if(n.type==='VariableDeclarator'&&n.id.name&&fn==='')fn=n.id.name;
 const add=(kind,a,b,to)=>out.push([kind,fn,a,b,to]);
 if((n.type==='BinaryExpression'||n.type==='LogicalExpression')&&swap[n.operator]&&!(n.operator==='+'&&text(n))){
  const at=src.indexOf(n.operator,n.left.end);for(const to of swap[n.operator])add(n.operator+' -> '+to,at,at+n.operator.length,to)}
 if(n.type==='ConditionalExpression')add('branches swapped',n.consequent.start,n.alternate.end,src.slice(n.alternate.start,n.alternate.end)+':'+src.slice(n.consequent.start,n.consequent.end));
 if(n.type==='Literal'&&typeof n.value==='number')add(n.raw+' + 1',n.start,n.end,String(n.value+1));
 if(n.type==='UnaryExpression'&&n.operator==='!')add('! removed',n.start,n.start+1,'');
 if(n.type==='UnaryExpression'&&n.operator==='-')add('- removed',n.start,n.start+1,' ');
 if(n.type==='IfStatement')add('if never',n.test.start,n.test.end,'false');
 if(n.type==='ReturnStatement'&&!n.argument)add('return removed',n.start,n.end,';');
 if(n.type==='ExpressionStatement'&&n.expression.type==='CallExpression')add('call removed',n.start,n.end,';');
 if(n.type==='MemberExpression'&&n.property.name==='min'&&n.object.name==='Math')add('min -> max',n.property.start,n.property.end,'max');
 if(n.type==='MemberExpression'&&n.property.name==='max'&&n.object.name==='Math')add('max -> min',n.property.start,n.property.end,'min');
 for(const k in n){const v=n[k];if(Array.isArray(v))v.forEach(x=>walk(x,fn));else if(v&&typeof v==='object'&&v.type)walk(v,fn)}}
walk(acorn.parse(src,{ecmaVersion:'latest'}),'');console.log(JSON.stringify(out))"""


def python_sites(source: str):
    """(kind, function, start, end, replacement): byte offsets of every single error this file can get."""
    data = source.encode()
    starts = [0]
    for line in data.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    begin = lambda n: starts[n.lineno - 1] + n.col_offset
    end = lambda n: starts[n.end_lineno - 1] + n.end_col_offset
    found = []

    def between(left, right, op, function):
        old, new = SWAP[type(op)]
        gap = re.search(rb'\s+'.join(re.escape(w.encode()) for w in old.split()), data[end(left):begin(right)])
        if gap:
            found.extend((f'{old} -> {to}', function, end(left) + gap.start(), end(left) + gap.end(), to) for to in new)

    def walk(node, function):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            function = node.name
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return
        if isinstance(node, ast.Compare):
            for left, op, right in zip([node.left, *node.comparators], node.ops, node.comparators):
                between(left, right, op, function)
        if isinstance(node, ast.BoolOp):
            for left, right in zip(node.values, node.values[1:]):
                between(left, right, node.op, function)
        if isinstance(node, ast.BinOp) and type(node.op) in SWAP and not any(
                isinstance(s, ast.JoinedStr) or isinstance(s, ast.Constant) and isinstance(s.value, str) for s in (node.left, node.right)):
            between(node.left, node.right, node.op, function)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float, bool):
            v = node.value
            to = str(not v) if isinstance(v, bool) else str(v + 1) if isinstance(v, int) else repr(v * 1.5 or 1.)
            found.append((f'{v} -> {to}', function, begin(node), end(node), to))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub, ast.Invert)):
            found.append((f'{type(node.op).__name__} removed', function, begin(node), begin(node) + (3 if isinstance(node.op, ast.Not) else 1), ' '))
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
            if name in CALLS:
                found.append((f'{name} -> {CALLS[name]}', function, end(node.func) - len(name), end(node.func), CALLS[name]))
        if isinstance(node, ast.IfExp):
            body, other = (data[begin(n):end(n)].decode() for n in (node.body, node.orelse))
            found.append(('branches swapped', function, begin(node.body), end(node.orelse),
                          f'{other}{data[end(node.body):begin(node.orelse)].decode()}{body}'))
        if isinstance(node, (ast.Raise, ast.Continue, ast.Break, ast.Return, ast.AugAssign)) or isinstance(node, ast.Assign) and not isinstance(
                node.targets[0], (ast.Name, ast.Tuple)) or isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            found.append((f'{type(node).__name__} removed', function, begin(node), end(node), 'pass'))
        for name, value in ast.iter_fields(node):
            if name in ('annotation', 'returns', 'decorator_list'):
                continue
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST):
                    walk(child, function)
    walk(ast.parse(source), '')
    return found


def page_sites(source: str):
    at = source.rindex('<script>') + 8
    code = source[at:source.rindex('</script>')]
    out = subprocess.run(['node', '--expose-internals', '-e', JS_SITES], input=code, capture_output=True, encoding='utf-8', check=True).stdout
    byte = lambda n: len(source[:at].encode()) + len(code.encode('utf-16-le')[:2 * n].decode('utf-16-le').encode())
    return [(kind, fn, byte(a), byte(b), to) for kind, fn, a, b, to in json.loads(out)]


def sites(tree: Path, target: str):
    name, _, functions = target.partition(':')
    source = (tree / name).read_text(encoding='utf-8')
    found = (page_sites if name.endswith('.html') else python_sites)(source)
    data, wanted, out = source.encode(), set(filter(None, functions.split(','))), []
    for kind, function, a, b, to in found:
        if wanted and function not in wanted:
            continue
        start = data.rfind(b'\n', 0, a) + 1
        stop = data.find(b'\n', b)
        out.append(dict(file=name, line=data.count(b'\n', 0, a) + 1, function=function, kind=kind, start=a, end=b, to=to,
                        code=data[max(start, a - 60):min(stop, b + 60)].decode(errors='ignore').strip()))
    return out


class Judge:
    """Runs pytest in a child that already has pandas and the like, so that one mutant costs its tests and little more."""

    def __init__(self, tree, coverage_file, junit, first=''):
        import coverage
        self.tree, self.data = Path(tree).resolve(), coverage.CoverageData(coverage_file)
        self.data.read()
        self.seconds = {f"{c.get('classname').replace('.', '/')}.py::{c.get('name')}": float(c.get('time'))
                        for c in ElementTree.parse(junit).iter('testcase')}
        self.lines = {}
        for path in self.data.measured_files():
            per = defaultdict(set)
            for line, contexts in self.data.contexts_by_lineno(path).items():
                per[line] = {c.rpartition('|')[0] for c in contexts if c}
            self.lines[next((n for n in ('build_site.py',) if path.endswith(n)), '/'.join(Path(path).parts[-2:]))] = per
        self.hits = defaultdict(int, {t: 20 for t in self.seconds if first and re.search(first, t)})
        self.page = {t for p in (self.tree / 'tests').glob('test_*.py') for t in self.page_tests(p)}

    def page_tests(self, path):
        """Tests that run the page's script: they, or a helper of theirs in the same file, ask for `phone` or read mobile.html."""
        def runs(node, words):
            return any(isinstance(n, ast.Name) and n.id in words or isinstance(n, ast.arg) and n.arg in words
                       or isinstance(n, ast.Constant) and n.value in ('mobile.html', 'web/mobile.html') for n in ast.walk(node))
        functions = [n for n in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(n, ast.FunctionDef)]
        words = {'phone', 'TEMPLATE'}
        words |= {n.name for n in functions if runs(n, words)}
        names = {f'tests/{path.name}::{n.name}' for n in functions if n.name in words or runs(n, words)}
        return [t for t in self.seconds if t.partition('[')[0] in names]

    def first(self, m):
        if m['file'].endswith('.html'):
            ids = self.page
        else:
            lines = self.lines.get(m['file'], {})
            ids = lines.get(m['line']) or set().union(*lines.values())     # a constant is read when the file is imported
        return sorted(ids, key=lambda t: self.seconds.get(t, 9) / (1 + 5 * self.hits[t]))

    def second(self, m, tried):
        """The page's data is built once and kept: only the first test that asks for it is seen running the program's lines."""
        ids = self.page if m['file'] in ('build_site.py', 'edge/research.py') else set()
        return sorted(ids - set(tried), key=self.seconds.get)

    def tests(self, ids, limit):
        """(noticed, how) for the tree as it is now."""
        log = self.tree.parent / f'{self.tree.name}.log'
        pid = os.fork()
        if not pid:
            os.setsid()
            os.chdir(self.tree)
            sys.path[:0] = [str(self.tree)]
            sys.dont_write_bytecode = True
            handle = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
            os.dup2(handle, 1)
            os.dup2(handle, 2)
            import pytest
            code = pytest.main(['-x', '-q', '-p', 'no:cacheprovider', '-W', 'ignore', '--tb=line', *ids])
            os._exit(int(code))
        until = time.time() + limit
        while time.time() < until:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                code = os.waitstatus_to_exitcode(status)
                lines = [x for x in log.read_text(errors='ignore').splitlines() if x.startswith(('FAILED', 'ERROR'))]
                return code != 0, f'{code} {lines[0][:160] if lines else ""}'
            time.sleep(.05)
        os.killpg(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        return True, 'timeout'

    def judge(self, m, budget):
        path = self.tree / m['file']
        original = path.read_bytes()
        try:
            path.write_bytes(original[:m['start']] + m['to'].encode() + original[m['end']:])
            ids = self.first(m)
            if not ids:
                return dict(m, noticed=False, how='no test runs this line')
            limit = lambda t: 60 + 8 * sum(self.seconds.get(x, 1) for x in t)
            total, chosen = 0, []
            for t in ids:
                total += self.seconds.get(t, 1)
                if total <= budget or not chosen:
                    chosen.append(t)
            for part in (chosen[:10], chosen[10:], self.second(m, ids) if len(chosen) == len(ids) else []):
                if part:
                    noticed, how = self.tests(part, limit(part))
                    if noticed:
                        break
            if found := re.search(r'(tests/\S+?::.+?)(?: - |$)', how):
                self.hits[found[1]] += 1
            how += f' ({len(chosen)} of {len(ids)} tests)'
            return dict(m, noticed=noticed, how=how)
        finally:
            path.write_bytes(original)


def run(a):
    tree = Path(a.tree).resolve()
    if subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=tree, capture_output=True, text=True).stdout.strip():
        raise SystemExit(f'{tree} has changes: use a fresh clone, the planted errors are written there')
    picked = []
    if a.again:                                             # the same errors as in an earlier result, for a comparison
        picked = [m for m in map(json.loads, Path(a.again).read_text().splitlines()) if a.all or not m['noticed']]
    for target in a.targets:
        found = sites(tree, target)
        random.Random(a.seed).shuffle(found)
        picked += found[:a.sample]
    picked = picked[a.part - 1::a.parts]
    import exchange_calendars.exchange_calendar_xhkg, hypothesis, numpy, pandas, pytest, yfinance  # noqa: E401,F401  shared by all children
    judge = Judge(tree, a.coverage, a.junit, a.first)
    done = {(m['file'], m['start'], m['end'], m['to']) for m in map(json.loads, open(a.out, encoding='utf-8'))} if os.path.exists(a.out) else set()
    picked = [m for m in picked if (m['file'], m['start'], m['end'], m['to']) not in done]      # goes on after an interruption
    if picked and all(m['file'].endswith('.html') for m in picked):                              # the scan behind the page stays the same
        os.chdir(tree)
        sys.path[:0] = [str(tree), str(tree / 'tests')]
        import test_phone_page
        test_phone_page.built_demo()
    with open(a.out, 'a', encoding='utf-8') as out:
        for m in picked:
            started = time.time()
            result = judge.judge(m, a.budget)
            result['seconds'] = round(time.time() - started, 1)
            print(json.dumps(result, ensure_ascii=False), file=out, flush=True)


def report(a):
    rows = [json.loads(x) for f in a.results for x in Path(f).read_text(encoding='utf-8').splitlines()]
    per = defaultdict(list)
    for r in rows:
        per[r['file']].append(r['noticed'])
    for name, hits in per.items():
        print(f'{name:24} {sum(hits):4}/{len(hits):<4} {sum(hits) / len(hits):.0%}')
    for r in rows:
        if not r['noticed']:
            print(f"\n{r['file']}:{r['line']} {r['function']}  [{r['kind']}]  {r['how']}\n    {r['code']}")


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True)
    r = s.add_parser('run')
    r.set_defaults(go=run)
    for name in ('--tree', '--coverage', '--junit', '--out'):
        r.add_argument(name, required=True)
    r.add_argument('--sample', type=int, default=40, help='errors per file')
    r.add_argument('--seed', type=int, default=1)
    r.add_argument('--budget', type=float, default=25, help='seconds of tests for one error, as measured in --junit')
    r.add_argument('--first', default='test_sig_re', help='regular expression: tests to try before the quick ones')
    r.add_argument('--part', type=int, default=1)
    r.add_argument('--parts', type=int, default=1, help='split the work over several processes, one tree each')
    r.add_argument('--again', help='repeat the survivors of an earlier result file')
    r.add_argument('--all', action='store_true', help='with --again: every error of that file')
    r.add_argument('targets', nargs='*')
    q = s.add_parser('report')
    q.set_defaults(go=report)
    q.add_argument('results', nargs='+')
    args = p.parse_args()
    args.go(args)
