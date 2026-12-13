# Usage: small-tic-tac-toe

263 model calls, $0.2417 in total.

```
by agent                  calls cached     input    output   reason.     cost $
-------------------------------------------------------------------------------
Test Engineer                92      0   1890699    104025     56895   0.072650
Developer                    34      0    661628     35043     12976   0.045065
Architect                    22      0    374723    107887     20164   0.045063
Design Reviewer              26      0    342689     42098     36467   0.025181
DevOps                        8      0     43235      2697       799   0.017811
Explorer                     57      0    294791     21615     17324   0.016754
Requirements Analyst          7      0     15062     13003      5656   0.010226
Consistency Keeper            5      0     38443      4444      1906   0.004966
Orchestrator                  5      0     18786       375         0   0.002425
Bug Fixer                     7      0     36852      1446       368   0.001564
total                                                                  0.241706
```

## By phase

```
phase           calls  model time     cost $
--------------------------------------------
requirements        7        1:01     0.0080
design             29        6:18     0.0368
code               26        2:34     0.0328
tests              51        5:57     0.0403
deployment         79        4:34     0.0455
maintenance        71       13:31     0.0783
```
