# Ethical Hyper-Velocity (EHV)

> Governance as a property of the running system, not a record made afterwards.

**Author:** Riddhi Mohan Sharma, Independent Researcher · [riddhimohan.com](https://www.riddhimohan.com)
**Paper:** [arXiv:2605.17909](https://arxiv.org/abs/2605.17909)

## The problem
AI agents act in seconds. The policies that govern them are often checked weeks later, in an audit. EHV calls the gap between a policy change and its enforcement **Governance Latency**.

Zero trust asks *who* is acting. For autonomous agents that is not enough: a trusted agent can still take a forbidden action, or follow a rule that has already changed.

## The idea
EHV asks two more questions before an agent acts: *is this action allowed*, and *is the policy behind that answer still current?* It is a hardware-rooted architecture that brings four ideas together:

1. **Constrained generation:** the agent is steered away from forbidden actions while it writes them.
2. **Policy synchronization:** policy changes reach every running agent without a central bottleneck.
3. **Attested policy epochs:** permission to act is time-limited and rooted in hardware. When it cannot be renewed, the agent stops.
4. **Formal verification:** the safety rules are checked in a mathematical model of limited size.

Each decision also leaves a record that names the policy behind it.

## Early projections (May 2026)
These graphs come from the first prototype. They are **simulated design projections, not measurements**.

![Simulated latency per decision for five scenarios, between about 0.67 and 0.80 ms](images/latency-simulated.png)

![Simulated throughput for five scenarios, between about 1,250 and 1,500 tokens per second](images/throughput-simulated.png)

## Status
EHV is a research prototype. It was first released on 10 May 2026 and described on arXiv on 18 and 31 May 2026. This repository was re-created on 29 December 2026 as an overview. The implementation, specifications, and evaluation data are not published here.

## Citation
See [CITATION.cff](CITATION.cff), or:

```bibtex
@misc{sharma2026ehv,
  title={Ethical Hyper-Velocity (EHV): A Hardware-Rooted Zero-Trust Runtime Enforcement Architecture for Agentic AI Systems},
  author={Sharma, Riddhi Mohan},
  year={2026},
  eprint={2605.17909},
  archivePrefix={arXiv},
  primaryClass={cs.AI},
  doi={10.48550/arXiv.2605.17909}
}
```

## Rights
© 2026 Riddhi Mohan Sharma. All rights reserved; see [LICENSE](LICENSE). For research collaboration or licensing, use the contact details at [riddhimohan.com](https://www.riddhimohan.com).
