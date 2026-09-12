# 实验 015：VM 的关系验证边界

## 研究问题

VDNC VM 只有在验证器能够拒绝错误输出时，才能通过重试提高可靠性。本实验研究验收本身的错误放行，而不是继续针对六道题优化提示。

旧 `relation_claim` 在目标实体之后搜索关系词，忽略否定、引用、条件、问题以及后续实体。因此“A不是最便宜”和“A响应140毫秒，B最便宜”都会满足 A/cheapest。`numbers_grounded` 只检查数字集合是否来自证据，无法发现 A、B 的数值互换。

## 冻结审计集

修改验证器前创建 `benchmarks/relation-verifier-audit.json` 并运行基线。共 32 条：10 条受支持的正确关系表达、18 条错误或未作出肯定关系声明的表达、2 条正确但超出受控语法的表达、2 条数值绑定探针（一正一反）。`expected` 表示该输出是否应满足指定任务语义，不以新解析器的接受结果作为标签。

两份审计报告的语料 SHA-256 相同：

`47d9991f849ffb58f9b5ea1f79c130b4a37fb38cc1758b5858ed51a05134b14e`

| 指标 | 旧验证器 | 收紧后 |
| --- | --- | --- |
| 错误放行 | 19/19 负例 | 1/19 负例 |
| 错误拒绝 | 1/13 正例 | 2/13 正例 |
| 审计模型调用 | 0 | 0 |

报告为根目录下的 `relation-verifier-baseline.json` 与 `relation-verifier-strict.json`。这些案例用于开发和回归，不是独立留出集，不能把以上比例解释为真实用户分布上的准确率。

## 实现变化

`relation_claim` 从子串搜索改为完整解析受控肯定陈述：单个大写字母实体，可选“方案”和“的”，随后是与关系类型匹配的受支持指标及关系词。可用句号、分号或新实体前的逗号分隔；末尾括号只接受数字及受支持指标、单位组成的列表。完整消费文本，避免忽略关系前后的否定或限定内容。相同实体的已识别相反延迟关系也会拒绝。

无法解析时反馈“关系未验证（缺失、冲突或表达不在受支持语法内）”，并给出可重写的格式。它不再将所有失败都描述成缺少关系，也不声称未识别的表达必然为假。运行时仍沿用已有失败重试机制。

这是明确的精度与覆盖取舍：例如“价格方面最便宜的是A”和“B比A更快”本身正确，但目前不会获得验证通过。含额外自由叙述、未支持的单位、其他实体形式也可能被拒绝。该限制已写入 README；没有宣称覆盖任意中文。

## VM 层验证

- 增加冻结语料回归、30 组实体配对的 150 条变形断言、冲突及异常契约检查。
- 运行时测试让写作能力先输出“A不是最便宜”，再根据反馈输出正确陈述。执行轨迹确认：证据执行一次，写作执行两次，首次拒绝、第二次通过。这是受控测试替身，证明调度路径，不证明真实模型一定能修好。
- 72 项单元测试全部通过。
- 重放实验 014 的原六题、名称置换和旧写作回归报告：44 条历史成功成稿仍全部通过最终契约。重放只检查原成稿与依赖证据，不运行编译或模型，也不衡量新的生成分布。
- 真实 gemma3:4b、temperature=0.2、seed=11 的原六题 e2e 冒烟检查为 6/6；6 次模型调用，零重试，平均 1.68 秒/题。预热单独计。报告为 `implicit-contract-strict-verifier-seed11.json`，不能由单 seed 推断全面稳定性。

## 尚未解决的边界

剩余错误放行是数值交换：

证据：A响应140毫秒、价格0.02元；B响应80毫秒、价格0.05元。

错误输出：A最便宜（响应80毫秒，价格0.05元）；B最快（响应140毫秒，价格0.02元）。

关系陈述符合契约，所有数字都存在于证据，因而当前两条规则仍放行；但实体与数值绑定错误。本轮没有用关系解析器暗中承担数值绑定，也没有删除该负例来制造零错误报告。

更根本地，`relation_claim` 验证的是“输出明确陈述了契约要求的关系”，不是“关系已经从证据计算证明”。下一步应引入实体—指标—数值的类型化事实，由工具计算比较关系，形成可验证的证据，再检查成稿中的对应绑定。还需检查契约编译本身是否忠实表达请求。只有这几层分别成立，VM 才能对最终任务的正确性作更强保证。

## 复现

```bash
python3 -m experiments.relation_verifier_audit --output relation-verifier-strict.json --replay-reports implicit-contract-relation-slots-multiseed.json relation-permutations-slots-multiseed.json grounded-writing-slots-regression.json
python3 -m unittest discover -s tests
python3 -m vdnc_vm benchmark benchmarks/grounded-writing-implicit.json --models gemma3:4b --modes e2e --temperature 0.2 --seeds 11 --compiler-attempts 1 --timeout-seconds 30 --output implicit-contract-strict-verifier-seed11.json
```

第一、二项不需要 Ollama。当前代码对应收紧版本，旧验证器基线结果已保存。
