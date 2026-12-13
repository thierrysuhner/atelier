# Usage: medium-recipe-planner

496 model calls, $0.4615 in total.

```
by agent                  calls cached     input    output   reason.     cost $
-------------------------------------------------------------------------------
Design Reviewer              19      0    462853    142130      8436   0.129844
Architect                    36      0   1339837    234946     18966   0.111615
Test Engineer               152      0   4215441    133219     70507   0.095426
Developer                   114      0   4013675    108419     45988   0.036236
Explorer                    107      0    672720     32224     23541   0.033230
Bug Fixer                    30      0    647908     14099     11557   0.020945
Requirements Analyst          7      0     25992     27095      8043   0.013955
Consistency Keeper           10      0    114908     10221      5223   0.012761
Orchestrator                 10      0     38852       679         0   0.003815
DevOps                       11      0     53324      2507       442   0.003720
total                                                                  0.461548
```

## By phase

```
phase           calls  model time     cost $
--------------------------------------------
requirements       10        2:28     0.0148
design             29        9:11     0.1429
code               66        8:48     0.0233
tests              60       11:07     0.0457
deployment        178        9:02     0.0733
maintenance       153       16:18     0.1615
```
