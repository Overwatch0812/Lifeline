# Lifeline evaluation

30 hand-written test messages the model never saw. Same system prompt for every model. base = Gemma 4 E2B without our fine-tuning; lifeline = our distil labs fine-tune; lifeline+rules = plus the backend safety rule (only raises urgency); gemini = big cloud model.

| Model | Valid JSON | Urgency acc. | CRITICAL recall | Under-triage | Counts acc. | Hazard acc. | Needs F1 | Invented numbers | Median latency |
|---|---|---|---|---|---|---|---|---|---|
| base | 100% | 73% | 10/14 | 23% | 73% | 83% | 0.79 | 20% | 8.4 s |
| lifeline | 100% | 80% | 11/14 | 13% | 87% | 97% | 0.81 | 7% | 4.7 s |
| lifeline+rules | 100% | 80% | 11/14 | 13% | 87% | 97% | 0.81 | 7% | 4.7 s |

## Urgency confusion matrix (lifeline+rules; rows = truth, columns = predicted)

| truth \ predicted | CRITICAL | HIGH | MEDIUM | LOW | failed |
|---|---|---|---|---|---|
| CRITICAL | 11 | 3 | 0 | 0 | 0 |
| HIGH | 0 | 7 | 1 | 0 | 0 |
| MEDIUM | 0 | 0 | 4 | 0 | 0 |
| LOW | 1 | 0 | 1 | 2 | 0 |

## Examples: base wrong, ours right (urgency)

- "dam leaking downstream houses should leave now": truth HIGH, base MEDIUM, ours HIGH
- "need wheelchair my dad left his at home during evac": truth MEDIUM, base LOW, ours MEDIUM
- "schnell hilfe frau krampfanfall hört nicht auf seit 10 min": truth CRITICAL, base HIGH, ours CRITICAL
