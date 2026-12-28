# Engineering and review policy

## Working with Reddit

When changing Reddit capture or media-extraction behavior, base normal behavior on observations of the live site and its responses. Check assumptions wherever a frontend or API change could silently lose posts, reduce media quality, or falsely mark an archive complete. Preserve verified data, make uncertainty visible with an actionable warning, and stop operations that would record contradictory evidence. When an unfamiliar layout makes coverage ambiguous, stop and explain what could not be verified. Add support for new layouts only after observing them and reproducing the failure in a focused test.

## Review policy

Evaluate review findings by their effect on users. Fix failures of supported behavior and add proportionate, general safeguards against consequential changes. Do not treat a synthetic counterexample as proof that a scenario occurs in supported use; establish that it occurs before adding specialized handling.

Prioritize safeguards against failures users may never notice, such as missing posts, reduced media quality, or false claims of completeness. Give low priority to failures users would notice immediately, such as an unnecessary save blocker, when there is no evidence that Reddit produces the triggering conditions.

Decline speculative recovery logic, changes with no meaningful user benefit, and fixes whose complexity outweighs their benefit. Preserve prior decisions unless new evidence changes the tradeoff.
