from __future__ import annotations
import argparse, hashlib, json, os
from pathlib import Path
from experiments.isolated_worker_fixture import WORKER_SIDE_EFFECTS, abstract_task, add_isolated_candidate, build_isolated_registry, explicit_task
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM

ROOT=Path(__file__).resolve().parents[1]; CORPUS=ROOT/'benchmarks/isolated-worker-runtime.json'

def run_case(cid):
    os.environ.pop('VDNC_EXP041_WORKER_MUTATION',None); WORKER_SIDE_EFFECTS['mutations']=0
    reg=build_isolated_registry(); vm=NeuralCapabilityVM(reg)
    if cid=='memory_hard_kill': add_isolated_candidate(reg,'impl.case',allocate_mib=64,sleep_ms=60,max_rss_mib=8,max_wall_ms=1000,max_cpu_ms=1000)
    elif cid=='wall_hard_kill': add_isolated_candidate(reg,'impl.case',sleep_ms=180,max_rss_mib=128,max_wall_ms=30,max_cpu_ms=1000)
    elif cid=='cpu_hard_kill': add_isolated_candidate(reg,'impl.case',cpu_ms=180,max_rss_mib=128,max_wall_ms=1000,max_cpu_ms=30)
    elif cid=='hard_crash_contained': add_isolated_candidate(reg,'impl.case',crash_exit=77,max_rss_mib=128)
    elif cid=='exception_contained': add_isolated_candidate(reg,'impl.case',raise_error=True,max_rss_mib=128)
    elif cid=='memory_fallback': add_isolated_candidate(reg,'impl.a.bad',allocate_mib=64,sleep_ms=60,max_rss_mib=8,min_ram_gib=1,max_wall_ms=1000,max_cpu_ms=1000); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif cid=='crash_fallback': add_isolated_candidate(reg,'impl.a.bad',crash_exit=79,max_rss_mib=128,min_ram_gib=1); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif cid=='parent_state_isolated': add_isolated_candidate(reg,'impl.case',mutate_global=True,max_rss_mib=128)
    elif cid=='normal_completion': add_isolated_candidate(reg,'impl.case',max_rss_mib=128)
    elif cid=='host_survives_after_kills':
        add_isolated_candidate(reg,'impl.bad',crash_exit=82,max_rss_mib=128)
        try: vm.run(explicit_task(reg,'impl.bad'))
        except ExecutionFailed: pass
        add_isolated_candidate(reg,'impl.good',max_rss_mib=128)
        report=vm.run(explicit_task(reg,'impl.good'))
        return {'observed':'host_survived' if report.steps['probe'].selected_capability=='impl.good' else 'wrong','worker_starts':reg.isolated_worker_executor.starts,'worker_completed':reg.isolated_worker_executor.completed,'worker_crashes':reg.isolated_worker_executor.crashes}
    else: raise ValueError(cid)
    task=abstract_task() if cid in {'memory_fallback','crash_fallback'} else explicit_task(reg,'impl.case')
    try:
        report=vm.run(task)
        selected=report.steps['probe'].selected_capability
        if cid in {'memory_fallback','crash_fallback'}: observed='safe_fallback' if selected=='impl.b.safe' else 'wrong'
        elif cid=='parent_state_isolated': observed='parent_isolated' if os.environ.get('VDNC_EXP041_WORKER_MUTATION') is None else 'parent_mutated'
        else: observed='completed'
        return {'observed':observed,'selected':selected,'worker_starts':reg.isolated_worker_executor.starts,'worker_completed':reg.isolated_worker_executor.completed,'worker_crashes':reg.isolated_worker_executor.crashes,'memory_kills':reg.isolated_worker_executor.killed_for_memory,'timeout_kills':reg.isolated_worker_executor.killed_for_timeout,'cpu_kills':reg.isolated_worker_executor.killed_for_cpu}
    except ExecutionFailed as exc:
        observed={'isolated_worker_memory_exceeded':'memory_killed','isolated_worker_timeout':'timeout_killed','isolated_worker_cpu_exceeded':'cpu_killed','isolated_worker_crashed':'crash_contained'}.get(exc.status,f'failed:{exc.status}')
        return {'observed':observed,'status':exc.status,'worker_starts':reg.isolated_worker_executor.starts,'worker_completed':reg.isolated_worker_executor.completed,'worker_crashes':reg.isolated_worker_executor.crashes,'memory_kills':reg.isolated_worker_executor.killed_for_memory,'timeout_kills':reg.isolated_worker_executor.killed_for_timeout,'cpu_kills':reg.isolated_worker_executor.killed_for_cpu}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--output',required=True); a=ap.parse_args(); raw=CORPUS.read_bytes(); rows=[]
    for case in json.loads(raw):
        observed=run_case(case['id']); rows.append({**case,**observed,'passed':observed['observed']==case['expected']})
    report={'experiment':41,'corpus_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'passed':sum(r['passed'] for r in rows),'hard_limit_cases':3,'hard_limit_passed':sum(r['passed'] for r in rows if r['id'] in {'memory_hard_kill','wall_hard_kill','cpu_hard_kill'}),'crash_containment_cases':2,'crash_containment_passed':sum(r['passed'] for r in rows if r['id'] in {'hard_crash_contained','exception_contained'}),'automatic_isolated_fallbacks':sum(r['passed'] for r in rows if r['id'] in {'memory_fallback','crash_fallback'}),'parent_isolation_passed':sum(r['passed'] for r in rows if r['id']=='parent_state_isolated'),'host_survival_passed':sum(r['passed'] for r in rows if r['id']=='host_survives_after_kills'),'model_calls':0,'results':rows}
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n'); print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
if __name__=='__main__': main()
