# Usage: large-sports-club

896 model calls, $1.1619 in total.

```
by agent                  calls cached     input    output   reason.     cost $
-------------------------------------------------------------------------------
Test Engineer               429      0  19732120    532980    365785   0.353287
Architect                    38      0   2020745    661719    294343   0.281028
Design Reviewer              40      0   1828731     98227     74470   0.244751
Developer                   108      0   8215428    137579     54979   0.125079
Bug Fixer                    81      0   1650820     51876     41978   0.055513
Explorer                    140      0    762618     42952     34471   0.047452
Requirements Analyst         12      0     60182     60770     22665   0.026496
Consistency Keeper           17      0    302321     25988     13839   0.019718
DevOps                       17      0    119820      5014      1530   0.005329
Orchestrator                 14      0     60784      1186         0   0.003256
total                                                                  1.161909
```

## By phase

```
phase           calls  model time     cost $
--------------------------------------------
requirements       15        4:38     0.0261
design             38       18:03     0.2806
code               52        5:57     0.0723
tests             119       14:56     0.0600
deployment        339       42:45     0.2770
maintenance       333       42:15     0.4458
```
