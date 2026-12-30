"""Exercise the exact offline JS used by all three WebViews, without any SSH access."""

from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]


class HandsetReportTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is optional")
    def test_mobile_report_engine(self):
        html = (ROOT / "src/mobile/shared/workbench.html").read_text(encoding="utf-8")
        code = html.split("  const evaluation=(()=>{", 1)[1].split(
            "    return {enter,leave,start,resume};", 1
        )[0]
        harness = r"""
const assert=require('node:assert/strict');
const matchMedia=()=>({addEventListener(){}});
const block=1048576, unique=a=>[...new Set(a)], runName=k=>k;
const sizeOf=s=>Buffer.byteLength(s);
"""
        assertions = r"""
const demo=example();
sourceData=demo;
data=normalize(demo.runs[0]);
setLayout(demo.plan);
assert.deepEqual(steps,[0,3,5,7]);
assert.equal(checkpoint(5),'5 · 最佳验证');
assert.equal(display(picks()[0],5),'24.00%');
path=1;
assert.equal(display(picks()[2],3),'45.00%');
assert.equal(display(picks()[2],7),'60.00%');
assert(!JSON.stringify(report).includes('最佳验证'));
const records=pasted('run_id,eval_set,step,step_label,tag,value\nA,val,7,Q,t,12\nA,val,7,Q,k,3\nA,test,7,X,t,15\nB,test,7,,k,4');
assert.equal(records.runs.length,3);
assert.equal(records.runs[1].lines.get('t')[0][1],15);
assert.equal(records.runs[0].labels.get(7),'Q');
assert.throws(()=>validate(normalize(records.runs[0]),demo.plan),/缺少指标/);
const pastedSet=pasted('[{"step":0,"metrics":{"eval":{"score":0},"total":0}},{"step":1,"total":4},{"step":3,"eval/score":3,"total":4}]');
data=normalize(pastedSet.runs[0]);
const c=pair('eval/score','Solved','total','percent');
const plan={groups:[{title:'Score',columns:[c]}],summary:{picks:[c],paths:[]}};
setLayout(plan);
assert.equal(display(c,0),'—');
assert.equal(display(c,1),'—');
assert.equal(display(c,3),'75.00%');
assert.equal(reading(c,3),75);
for(const bad of ['Step,x,x\n1,2,3','step,rate\n0,2%\n1,3','step,score\n2,3\n2,4','step,X\n-4,3','Step,score\n1,=1+1','Step,a,step_label\n1,1,Q\n1,3,R']){
  assert.throws(()=>pasted(bad));
}
assert.throws(()=>validate(normalize(pasted('Step\teval/score\ttotal\n0\t3\t2').runs[0]),plan));
assert.throws(()=>validate(normalize(pasted('Step\teval/score\ttotal\n0\t1%\t2').runs[0]),plan));
const many=automatic(Array.from({length:500},(_,i)=>'category'+i+'/x'));
assert.equal(many.groups.length,16);
assert.equal(many.summary.picks.length,3);
leave();
assert.equal(sourceData,null);
assert.equal(data,null);
assert.equal(steps.length,0);
assert.equal(stepIndex.size,0);
"""
        result = subprocess.run(
            [shutil.which("node"), "-"],
            input=harness + code + assertions,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=18,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
