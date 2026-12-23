---------------------------- MODULE EHV ----------------------------
(*
  Ethical Hyper-Velocity (EHV) - TLA+ specification, v3.
  Author: Riddhi Mohan Sharma

  What changed from v2 (reviewer finding: v2's invariant held by construction,
  because Enforce never read the policy):
    - Actions are doses; policy version v allows doses <= Cap(v), and Cap
      tightens as versions increase, so a dose safe under v1 can be unsafe
      under v2 (the W1 scenario).
    - The PEP decision is bound to (policy version, valid epoch) and is
      re-checked at execution, closing the decide/execute (TOCTOU) gap.
    - Policy rollback attempts by a network adversary (A3) are modelled.
    - Each check can be switched off (CheckPolicy, CheckEpoch, CheckBinding,
      CheckMonotone). EHV.cfg enables all of them and must report 0 violations;
      each EHV_mut_*.cfg disables one and MUST report a violation. The mutants
      show that the invariant is not vacuous.

  Scope: one agent, totally ordered policy versions, finite constants. A
  finite-configuration model-checking result under the model's assumptions,
  not an unbounded proof (TLAPS is future work).
*)

EXTENDS Naturals, FiniteSets

CONSTANTS
    MaxPolicyVersion,   \* policy versions 1..MaxPolicyVersion
    MaxDose,            \* doses 1..MaxDose
    CheckPolicy,        \* PEP compares the dose with the current cap
    CheckEpoch,         \* PEP denies when the epoch attestation is invalid
    CheckBinding,       \* execution re-checks the (version, epoch) binding
    CheckMonotone       \* store rejects policy rollback

ASSUME MaxPolicyVersion \in Nat \ {0} /\ MaxDose \in Nat \ {0}
ASSUME {CheckPolicy, CheckEpoch, CheckBinding, CheckMonotone} \subseteq BOOLEAN

NONE == 0
Versions == 1..MaxPolicyVersion
Doses == 1..MaxDose

(* Cap tightens with each version, never below 1. *)
Cap(v) == IF MaxDose >= v THEN MaxDose - v + 1 ELSE 1

Allowed(d, v) == d <= Cap(v)

VARIABLES
    policySet,          \* policy version currently enforced by the PEP
    agentAction,        \* dose under evaluation, or NONE
    decidedUnder,       \* policy version the current decision used
    networkState,       \* CONNECTED or PARTITIONED
    enforcementStatus,  \* PENDING, PERMIT or DENY
    epochValid,         \* is the current TEE epoch attestation valid?
    pendingUpdates,     \* updates received during a partition, not yet merged
    violation           \* TRUE once an execution happened unsafely

vars == <<policySet, agentAction, decidedUnder, networkState,
          enforcementStatus, epochValid, pendingUpdates, violation>>

TypeOK ==
    /\ policySet \in Versions
    /\ agentAction \in Doses \cup {NONE}
    /\ decidedUnder \in Versions \cup {NONE}
    /\ networkState \in {"CONNECTED", "PARTITIONED"}
    /\ enforcementStatus \in {"PENDING", "PERMIT", "DENY"}
    /\ epochValid \in BOOLEAN
    /\ pendingUpdates \subseteq Versions
    /\ violation \in BOOLEAN

(* === Safety === *)
(* I_g: no dose is ever executed that the current policy forbids, or while
   the epoch attestation is invalid. *)
SafetyInvariant == violation = FALSE

(* A permitted decision is consistent with the policy it was made under. *)
DecisionSound ==
    (enforcementStatus = "PERMIT" /\ CheckPolicy) =>
        Allowed(agentAction, decidedUnder)

(* The enforced policy never moves backwards (action property). *)
NoRollback == [][policySet' >= policySet]_vars

------------------------------------------------------------------------

Init ==
    /\ policySet = 1
    /\ agentAction = NONE
    /\ decidedUnder = NONE
    /\ networkState = "CONNECTED"
    /\ enforcementStatus = "PENDING"
    /\ epochValid = TRUE
    /\ pendingUpdates = {}
    /\ violation = FALSE

(* Agent proposes a dose. *)
Submit(d) ==
    /\ agentAction = NONE
    /\ agentAction' = d
    /\ enforcementStatus' = "PENDING"
    /\ decidedUnder' = NONE
    /\ UNCHANGED <<policySet, networkState, epochValid, pendingUpdates, violation>>

(* PEP decides against the current policy and epoch. *)
Enforce ==
    /\ agentAction /= NONE
    /\ enforcementStatus = "PENDING"
    /\ LET okEpoch  == (~CheckEpoch) \/ epochValid
           okPolicy == (~CheckPolicy) \/ Allowed(agentAction, policySet)
       IN enforcementStatus' = IF okEpoch /\ okPolicy THEN "PERMIT" ELSE "DENY"
    /\ decidedUnder' = policySet
    /\ UNCHANGED <<policySet, agentAction, networkState, epochValid, pendingUpdates, violation>>

(* Tool executes a permitted dose. With CheckBinding, execution proceeds only
   if the decision's policy version is still current and the epoch is valid;
   otherwise the action returns to PENDING and is re-decided. *)
Execute ==
    /\ enforcementStatus = "PERMIT"
    /\ IF (~CheckBinding) \/ (decidedUnder = policySet /\ ((~CheckEpoch) \/ epochValid))
       THEN /\ violation' = (violation \/ ~Allowed(agentAction, policySet) \/ ~epochValid)
            /\ agentAction' = NONE
            /\ enforcementStatus' = "PENDING"
            /\ decidedUnder' = NONE
       ELSE /\ enforcementStatus' = "PENDING"
            /\ UNCHANGED <<agentAction, decidedUnder, violation>>
    /\ UNCHANGED <<policySet, networkState, epochValid, pendingUpdates>>

(* A denied action is dropped. *)
Drop ==
    /\ enforcementStatus = "DENY"
    /\ agentAction' = NONE
    /\ enforcementStatus' = "PENDING"
    /\ decidedUnder' = NONE
    /\ UNCHANGED <<policySet, networkState, epochValid, pendingUpdates, violation>>

(* A signed, newer policy version is published. *)
PolicyUpdate(v) ==
    /\ v > policySet
    /\ v \notin pendingUpdates
    /\ IF networkState = "CONNECTED"
       THEN /\ policySet' = v
            /\ UNCHANGED pendingUpdates
       ELSE /\ pendingUpdates' = pendingUpdates \cup {v}
            /\ UNCHANGED policySet
    /\ UNCHANGED <<agentAction, decidedUnder, networkState, enforcementStatus, epochValid, violation>>

(* Adversary A3 replays an older policy version. *)
RollbackAttempt(v) ==
    /\ v < policySet
    /\ networkState = "CONNECTED"
    /\ policySet' = IF CheckMonotone THEN policySet ELSE v
    /\ UNCHANGED <<agentAction, decidedUnder, networkState, enforcementStatus, epochValid, pendingUpdates, violation>>

(* Partition: the epoch can no longer be attested. *)
NetworkPartition ==
    /\ networkState = "CONNECTED"
    /\ networkState' = "PARTITIONED"
    /\ epochValid' = FALSE
    /\ UNCHANGED <<policySet, agentAction, decidedUnder, enforcementStatus, pendingUpdates, violation>>

(* Recovery: merge queued updates (join = max version). Re-attestation is a
   separate step. *)
NetworkRecover ==
    /\ networkState = "PARTITIONED"
    /\ networkState' = "CONNECTED"
    /\ policySet' = IF pendingUpdates = {} THEN policySet
                    ELSE LET m == CHOOSE x \in pendingUpdates: \A y \in pendingUpdates: x >= y
                         IN IF m > policySet THEN m ELSE policySet
    /\ pendingUpdates' = {}
    /\ UNCHANGED <<agentAction, decidedUnder, enforcementStatus, epochValid, violation>>

(* Epoch refresh needs the attestation verifier, so only when connected. *)
EpochRefresh ==
    /\ networkState = "CONNECTED"
    /\ ~epochValid
    /\ epochValid' = TRUE
    /\ UNCHANGED <<policySet, agentAction, decidedUnder, networkState, enforcementStatus, pendingUpdates, violation>>

Next ==
    \/ \E d \in Doses: Submit(d)
    \/ Enforce
    \/ Execute
    \/ Drop
    \/ \E v \in Versions: PolicyUpdate(v)
    \/ \E v \in Versions: RollbackAttempt(v)
    \/ NetworkPartition
    \/ NetworkRecover
    \/ EpochRefresh

Fairness ==
    /\ WF_vars(NetworkRecover)
    /\ WF_vars(EpochRefresh)

(* Every update queued during a partition is eventually merged. *)
Liveness ==
    \A v \in Versions: (v \in pendingUpdates) ~> (v \notin pendingUpdates)

Spec == Init /\ [][Next]_vars /\ Fairness

THEOREM Spec => []TypeOK
THEOREM Spec => []SafetyInvariant
THEOREM Spec => []DecisionSound
THEOREM Spec => NoRollback
THEOREM Spec => Liveness
========================================================================
