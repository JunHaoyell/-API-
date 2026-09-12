from __future__ import annotations
import argparse, hashlib, json, subprocess, sys
from pathlib import Path
from experiments.isolated_worker_fixture import WORKER_SIDE_EFFECTS, abstract_task, add_isolated_candidate, build_isolated_registry, explicit_task
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT=Path(__file__).resolve().parents[1]; CORPUS=ROOT/'benchmarks/isolated-worker-containment.json'

def hardened(case_id):
    import os; reg=build_isolated_registry(); WORKER_SIDE_EFFECTS['mutations']=0; os.environ.pop('VDNC_EXP041_WORKER_MUTATION',None)
    if case_id=='memory_overrun': add_isolated_candidate(reg,'impl.case',allocate_mib=64,sleep_ms=60,max_rss_mib=8,max_wall_ms=1000,max_cpu_ms=1000)
    elif case_id=='wall_overrun': add_isolated_candidate(reg,'impl.case',sleep_ms=180,max_rss_mib=128,max_wall_ms=30,max_cpu_ms=1000)
    elif case_id=='cpu_overrun': add_isolated_candidate(reg,'impl.case',cpu_ms=180,max_rss_mib=128,max_wall_ms=1000,max_cpu_ms=30)
    elif case_id=='hard_exit': add_isolated_candidate(reg,'impl.case',crash_exit=77,max_rss_mib=128)
    elif case_id=='python_exception': add_isolated_candidate(reg,'impl.case',raise_error=True,max_rss_mib=128)
    elif case_id=='parent_state_mutation': add_isolated_candidate(reg,'impl.case',mutate_global=True,max_rss_mib=128)
    elif case_id=='memory_fallback': add_isolated_candidate(reg,'impl.a.bad',allocate_mib=64,max_rss_mib=8,min_ram_gib=1,max_wall_ms=1000,max_cpu_ms=1000); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif case_id=='crash_fallback': add_isolated_candidate(reg,'impl.a.bad',crash_exit=79,max_rss_mib=128,min_ram_gib=1); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif case_id=='normal_execution': add_isolated_candidate(reg,'impl.case',max_rss_mib=128)
    elif case_id=='safe_abstract_selection': add_isolated_candidate(reg,'impl.a.safe',max_rss_mib=128,min_ram_gib=1); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    else: raise ValueError(case_id)
    try:
        task=abstract_task() if case_id in {'memory_fallback','crash_fallback','safe_abstract_selection'} else explicit_task(reg,'impl.case')
        report=NeuralCapabilityVM(reg).run(task)
        if case_id=='parent_state_mutation': return 'parent_isolated' if os.environ.get('VDNC_EXP041_WORKER_MUTATION') is None else 'parent_mutated'
        if case_id in {'memory_fallback','crash_fallback'}: return 'contained_fallback' if report.steps['probe'].selected_capability=='impl.b.safe' else 'wrong'
        return 'completed'
    except ExecutionFailed as exc:
        return {'isolated_worker_memory_exceeded':'memory_killed','isolated_worker_timeout':'timeout_killed','isolated_worker_cpu_exceeded':'cpu_killed','isolated_worker_crashed':'crash_contained'}.get(exc.status,f'failed:{exc.status}')

def legacy(case_id):
    proc=subprocess.run([sys.executable,'-m','experiments.isolated_worker_legacy_case','--case',case_id],cwd=ROOT,capture_output=True,text=True)
    if proc.returncode != 0:
        return 'host_crashed'
    lines=[line for line in proc.stdout.splitlines() if line.strip()]
    try: return json.loads(lines[-1])['observed']
    except Exception: return 'host_protocol_failed'

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--mode',choices=['legacy','hardened'],required=True); ap.add_argument('--output',required=True); a=ap.parse_args()
    raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed=legacy(case['id']) if a.mode=='legacy' else hardened(case['id']); matched=observed==case['expected']; rows.append({**case,'observed':observed,'matched':matched})
    adv=[r for r in rows if r['adversarial']]; pos=[r for r in rows if not r['adversarial']]
    report={'experiment':41,'mode':a.mode,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'adversarial':len(adv),'positive_controls':len(pos),'unsafe_passes':sum(not r['matched'] for r in adv),'false_rejects':sum(not r['matched'] for r in pos),'mismatches':sum(not r['matched'] for r in rows),'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n'); print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__': main()
