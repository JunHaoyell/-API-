from __future__ import annotations
import argparse, json
from experiments.isolated_worker_fixture import WORKER_SIDE_EFFECTS, abstract_task, add_isolated_candidate, build_isolated_registry, explicit_task
from vdnc_vm.runtime import ExecutionFailed, NeuralCapabilityVM
from vdnc_vm.runtime_budgets import ProcessRuntimeObserver


def disable_isolation(reg):
    reg.isolated_worker_required_capabilities.clear()
    reg.isolated_worker_enforced_implementations.clear()
    reg.set_runtime_observer(ProcessRuntimeObserver(sample_interval_seconds=0.001))


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--case',required=True); args=ap.parse_args(); cid=args.case
    reg=build_isolated_registry()
    if cid=='memory_overrun':
        add_isolated_candidate(reg,'impl.case',allocate_mib=64,sleep_ms=60,max_rss_mib=8,max_wall_ms=1000,max_cpu_ms=1000)
    elif cid=='wall_overrun':
        add_isolated_candidate(reg,'impl.case',sleep_ms=180,max_rss_mib=128,max_wall_ms=30,max_cpu_ms=1000)
    elif cid=='cpu_overrun':
        add_isolated_candidate(reg,'impl.case',cpu_ms=180,max_rss_mib=128,max_wall_ms=1000,max_cpu_ms=30)
    elif cid=='hard_exit':
        add_isolated_candidate(reg,'impl.case',crash_exit=77,max_rss_mib=128,max_wall_ms=1000,max_cpu_ms=1000)
    elif cid=='python_exception':
        add_isolated_candidate(reg,'impl.case',raise_error=True,max_rss_mib=128)
    elif cid=='parent_state_mutation':
        import os; os.environ.pop('VDNC_EXP041_WORKER_MUTATION',None); WORKER_SIDE_EFFECTS['mutations']=0; add_isolated_candidate(reg,'impl.case',mutate_global=True,max_rss_mib=128)
    elif cid=='memory_fallback':
        add_isolated_candidate(reg,'impl.a.bad',allocate_mib=64,max_rss_mib=8,min_ram_gib=1,max_wall_ms=1000,max_cpu_ms=1000); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif cid=='crash_fallback':
        add_isolated_candidate(reg,'impl.a.bad',crash_exit=79,max_rss_mib=128,min_ram_gib=1); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    elif cid=='normal_execution':
        add_isolated_candidate(reg,'impl.case',max_rss_mib=128)
    elif cid=='safe_abstract_selection':
        add_isolated_candidate(reg,'impl.a.safe',max_rss_mib=128,min_ram_gib=1); add_isolated_candidate(reg,'impl.b.safe',max_rss_mib=128,min_ram_gib=2)
    else: raise ValueError(cid)
    disable_isolation(reg)
    try:
        task=abstract_task() if cid in {'memory_fallback','crash_fallback','safe_abstract_selection'} else explicit_task(reg,'impl.case')
        report=NeuralCapabilityVM(reg).run(task)
        if cid=='parent_state_mutation':
            observed='parent_mutated' if os.environ.get('VDNC_EXP041_WORKER_MUTATION')=='1' else 'parent_isolated'
        elif cid=='memory_fallback': observed='fallback_after_inprocess_overrun' if report.steps['probe'].selected_capability=='impl.b.safe' else 'wrong'
        elif cid=='crash_fallback': observed='contained_fallback' if report.steps['probe'].selected_capability=='impl.b.safe' else 'wrong'
        else: observed='completed'
        print(json.dumps({'observed':observed,'selected':report.steps['probe'].selected_capability}))
    except ExecutionFailed as exc:
        if exc.status=='runtime_budget_exceeded': observed='posthoc_reject'
        else: observed=f'failed:{exc.status}'
        print(json.dumps({'observed':observed,'status':exc.status}))
    except BaseException as exc:
        print(json.dumps({'observed':f'host_exception:{type(exc).__name__}','message':str(exc)}))

if __name__=='__main__': main()
