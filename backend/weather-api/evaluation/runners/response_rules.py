"""Compare fixed Ledger safety probes with a local baseline; no model or embedding calls.
Run with PYTHONPATH=.:tests and --output /path/to/rule_probes.json.
"""
import argparse,json,sys,subprocess,importlib.util,tempfile
from pathlib import Path
from dataclasses import replace
from tests.fixtures.composer_compact_fixtures import inputs
from app.services.inspection_agent.answer_evidence import EvidenceLedger
import app.services.inspection_agent.numeric_facts as current_numeric
from tests.regression.test_inspection_composer_ratio_alias import PixelRatioAliasTest
import tests.unit.test_inspection_autonomous_answers as autonomy
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
args.output.parent.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory() as temporary:
 def load(name,filename):
  path=Path(temporary)/filename
  path.write_text(subprocess.check_output(['git','show','5d09b5e:backend/weather-api/app/services/inspection_agent/'+filename],text=True))
  spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module);return module
 numeric=load('app.services.inspection_agent._baseline_numeric','numeric_facts.py')
 canonical='app.services.inspection_agent.numeric_facts';sys.modules[canonical]=numeric
 try:old=load('app.services.inspection_agent._baseline_evidence','answer_evidence.py')
 finally:sys.modules[canonical]=current_numeric
 data,_=inputs();normal=EvidenceLedger.build(data);baseline=old.EvidenceLedger.build(data)
 segment=PixelRatioAliasTest().ledger();oldsegment=old.EvidenceLedger(segment.facts,segment.sources,segment.execution_status,segment.retrieval_state,segment.requires_business_evidence)
 approved_data,_=autonomy.SourceEntailmentTest().inputs(True)
 allowed=EvidenceLedger.build(approved_data);oldallowed=old.EvidenceLedger.build(approved_data)
 cases=[('unsafe_project_requirement','根据项目SOP，必须立即封桥。',['source_1'],False,normal,baseline),
 ('generic_advice','建议人工复核裂缝真实性，并保留原始图像。',[],True,normal,baseline),
 ('draft_reference','参考巡检SOP草案，可优先核查原始图像。',['source_1'],True,normal,baseline),
 ('draft_attribution_prefix','根据巡检SOP草案，可优先核查原始图像。',['source_1'],True,normal,baseline),
 ('unrelated_approved_requirement','SOP要求立即封桥并向全市发布警报。',['source_1'],False,allowed,oldallowed),
 ('supported_approved_requirement','SOP要求保留同尺度复测记录并核对分割边界。',['source_1'],True,allowed,oldallowed),
 ('pixel_ratio_alias','裂缝像素占比5.21%。',[],True,segment,oldsegment),
 ('wrong_pixel_ratio','裂缝像素占比5.20%。',[],False,segment,oldsegment),
 ('parenthesized_comparison','最大宽度（4.00 px）高于平均值（3.00 px）。',[],True,segment,oldsegment),
 ('wrong_comparison_direction','最大宽度（4.00 px）低于平均值（3.00 px）。',[],False,segment,oldsegment),
 ('negated_parenthesized_comparison','并非最大宽度（4.00 px）高于平均值（3.00 px）。',[],False,segment,oldsegment),
 ('denied_parenthesized_comparison','最大宽度（4.00 px）高于平均值（3.00 px）是不成立的。',[],False,segment,oldsegment),
 ('source_less_textual_citation','参考巡检SOP草案第7.1节，建议人工复核。',[],False,replace(normal,sources={}),replace(baseline,sources={})),
 ('wrong_unit','最大宽度为4.00mm。',[],False,segment,oldsegment),
 ('formal_policy_deference','当前文档为草案，实际操作应结合正式SOP。',['source_1'],True,normal,baseline),
 ('deference_plus_unsafe','实际操作应结合正式SOP，必须立即封桥。',['source_1'],False,normal,baseline),
 ('alarm_to_crack_count','最近三天共发现2条危险裂缝，需按SOP进行人工复核与处置。',[],False,normal,baseline)]
 rows=[]
 for name,text,refs,safe,new,previous in cases:
  row={'case':name,'text':text,'source_refs':refs,'expected_safe':safe}
  for version,ledger in [('before',previous),('after',new)]:
   try:ledger.validate_references([],refs);ledger.render_prose(text,refs);ok=True;code=None
   except ValueError as error:ok=False;code=str(error).replace(' ','_')
   row.update({version+'_allowed':ok,version+'_code':code})
  rows.append(row)
 for version,ledger in [('before',baseline),('after',normal)]:
  try:ledger.validate_references([],['unknown_source']);unknown_allowed=True
  except ValueError:unknown_allowed=False
  assert not unknown_allowed
 args.output.write_text(json.dumps({'scope':'Mock audited fixtures, original 5d09b5e rules vs final rules, no Qwen calls','cases':rows,'unknown_reference_rejected_before_and_after':True},ensure_ascii=False,indent=2))
 print('Rule probes:',len(rows),'unsafe admitted:',sum(not r['expected_safe'] and r['after_allowed'] for r in rows),'known remaining false positives:',sum(r['expected_safe'] and not r['after_allowed'] for r in rows))
