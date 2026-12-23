import atexit
import time
import functools
import json
from collections.abc import Mapping
from ..sync.store import PolicyStore, CausalPolicyStore, global_policy_store  # noqa: F401
from ..enclave.enclave import Enclave
from .gbom import global_gbom_log


class GovernanceError(Exception):
    """Raised when an agent action violates a policy invariant."""
    pass


class PolicyConflictError(GovernanceError):
    """ESCALATE: the decision read a policy key with an unresolved concurrent
    conflict (see CausalPolicyStore.conflicted_keys). The action is not run."""


class _TrackedPolicies(Mapping):
    """Read-only policy view handed to constraint functions while some policy
    key is conflicted. Not a dict subclass, so every access goes through
    __getitem__ / __iter__ and is recorded (iteration counts as reading every
    key); dict-only paths such as json.dumps(policies) raise, which the
    engine turns into ESCALATE (fail closed). With no conflicted keys the
    constraint gets a plain dict, as before."""

    def __init__(self, data):
        self._data = dict(data)
        self._read = set()
        self._read_all = False

    def __getitem__(self, key):
        self._read.add(key)
        return self._data[key]

    def __iter__(self):
        self._read_all = True
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def read_any(self, keys):
        return bool(keys) and (self._read_all or bool(self._read & set(keys)))


class EHVEngine:
    """
    Pillar 3: The Policy Enforcement Point (PEP) in JIT

    Provides the governance-aware hook for agentic actions.
    Implements the TLA+ Enforce action: evaluates (action, constraints)
    and returns PERMIT | DENY | ESCALATE.

    Matches TLA+ behaviour (EHV.tla v3):
      - epochValid=FALSE → DENY all (fail-safe). invalidate_epoch() models
        NetworkPartition: attestation cannot be renewed (DENY all, even after
        the epoch expires) until restore_connectivity() (NetworkRecover);
        the next action then re-attests (EpochRefresh).
      - Enforce: the decision is made against an attested policy digest and
        a valid epoch, and both are recorded (decidedUnder).
      - Execute with CheckBinding: immediately before the tool runs, the
        policy digest and epoch id are re-checked; if either changed the
        action is re-decided (at most max_redecide times), else DENY.
      - epochValid=TRUE + UnsafeAction → DENY; SafeAction → PERMIT
      - constraint_func raises → ESCALATE; decision reads a conflicted
        policy key → ESCALATE (PolicyConflictError)
    Rollback rejection (CheckMonotone) lives in CausalPolicyStore.

    Residual gap: the binding check and the tool call are not one atomic
    step (the store lock is not held across the tool call), so an update
    landing in that window is enforced from the next action on.
    """

    def __init__(self, epoch_duration=60, policy_store=None,
                 enclave=None, gbom_log=None, max_redecide=2):
        self.epoch_duration = epoch_duration
        self._last_attestation = 0
        self._epoch_hash = None
        self._epoch_id = 0
        self._epoch_valid = False  # Start invalid; first action triggers attestation
        self.tee_measurement = ""
        self.max_redecide = max_redecide
        self._partitioned = False  # set by invalidate_epoch(), engine-level

        # Dependency injection (MAJOR-2 fix). Default: the causal store;
        # the LWW PolicyStore is legacy/insecure (physical timestamps).
        self.policy_store = (policy_store if policy_store is not None
                             else global_policy_store)
        self.enclave = enclave or Enclave()
        self.gbom_log = gbom_log or global_gbom_log

    def _verify_epoch(self):
        """
        Pillar 2: Epoch-based Attestation Caching

        Returns (re_attested: bool, attestation_valid: bool)

        Per the paper:
          Verify(a) = O(1) if H_p^local == H_p^epoch
                    = Re-attest otherwise
        H_p^local is the store's cached digest (recomputed only after a
        policy mutation), so the hot path is a constant-time comparison.
        """
        now = time.time()
        local_hash = self.policy_store.get_hash()

        # Epoch expired, first run, or invalidated (partition) → must
        # re-attest. If the verifier is unreachable, fail closed.
        if (now - self._last_attestation > self.epoch_duration
                or self._epoch_hash is None or not self._epoch_valid):
            return self._do_attestation(local_hash, now)

        # Epoch still valid → O(1) hot-path comparison
        if local_hash != self._epoch_hash or not self.enclave.verify_epoch(local_hash):
            # Hash mismatch → policy changed mid-epoch → force re-attestation
            return self._do_attestation(local_hash, now)

        return False, True  # Hot-path: no re-attestation needed, epoch valid

    def _do_attestation(self, policy_hash, now):
        """Performs remote attestation and updates epoch state.
        Any failure leaves the epoch invalid (fail-closed)."""
        if self._partitioned:
            # Verifier unreachable until restore_connectivity(), whatever
            # the injected enclave/TEE adapter supports.
            self._epoch_valid = False
            return False, False
        try:
            report = self.enclave.attest(policy_hash)
        except Exception:
            # Cannot reach KBS / attestation verifier (e.g. partition)
            self._epoch_valid = False
            return False, False
        try:
            if report.get("policy_hash") != policy_hash:
                raise ValueError("attestation report is for a different policy")
            epoch_id = report["epoch_id"]
            valid = report["attestation_status"] == "VALID"
            measurement = report.get("measurement", "")
        except Exception:
            # Malformed report: fail closed (logged as DENY by enforce)
            self._epoch_valid = False
            return True, False
        self._epoch_hash = policy_hash
        self._epoch_id = epoch_id
        self._last_attestation = now
        self._epoch_valid = valid
        self.tee_measurement = measurement
        return True, self._epoch_valid

    def emergency_epoch_reset(self):
        """
        EMERGENCY_EPOCH_RESET signal (Paper Section VI.D).
        Forces immediate re-attestation, reducing ESW to
        network propagation latency (<1s). Fails closed if the verifier
        is unreachable.
        """
        local_hash = self.policy_store.get_hash()
        self._do_attestation(local_hash, time.time())

    def invalidate_epoch(self):
        """
        Simulates epoch invalidation due to network partition.
        Matches TLA+ NetworkPartition: epochValid' = FALSE and the network
        is PARTITIONED, so attestation cannot be renewed (all actions DENY)
        until restore_connectivity().
        """
        self._epoch_valid = False
        self._partitioned = True
        self.enclave.invalidate()
        partition = getattr(self.enclave, "partition", None)
        if callable(partition):
            partition()

    def restore_connectivity(self):
        """
        Matches TLA+ NetworkRecover. The epoch stays invalid; the next
        action (or emergency_epoch_reset) re-attests (EpochRefresh).
        """
        self._partitioned = False
        restore = getattr(self.enclave, "restore_connectivity", None)
        if callable(restore):
            restore()

    def _snapshot(self):
        snap = getattr(self.policy_store, "snapshot", None)
        if callable(snap):
            return snap()
        return self.policy_store.get_hash(), self.policy_store.get_all(), set()

    def _binding_holds(self, policy_hash, epoch_id):
        """O(1): decision's (digest, epoch) still current and epoch valid."""
        return (self._epoch_valid
                and self._epoch_id == epoch_id
                and self._epoch_hash == policy_hash
                and self.policy_store.get_hash() == policy_hash
                and self.enclave.verify_epoch(policy_hash))

    def enforce(self, constraint_func):
        """
        Decorator for agentic actions.
        Implements G(a, C) ∈ {PERMIT, DENY, ESCALATE}
        """
        def decorator(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                start_time = time.perf_counter()
                action_name = func.__name__
                action_args = json.dumps(
                    {"args": args, "kwargs": kwargs}, default=str)

                def log(result, policy_hash, epoch_id, valid):
                    self.gbom_log.append(
                        action_name, action_args, policy_hash,
                        epoch_id, result, valid, self.tee_measurement)

                policy_hash = None
                for _ in range(self.max_redecide + 1):
                    re_attested, attestation_valid = self._verify_epoch()
                    policy_hash, values, conflicted = self._snapshot()
                    epoch_id = self._epoch_id

                    # CRITICAL-1 fix: TLA+ fail-safe
                    # If epoch is invalid, DENY all actions regardless of constraint
                    if not attestation_valid:
                        log("DENY", policy_hash, epoch_id, False)
                        # Task 1: Strict Fail-Closed Partition Semantics
                        raise GovernanceError(
                            "DENIED: Epoch attestation invalid (fail-closed partition)")
                    if policy_hash != self._epoch_hash:
                        continue  # policy moved since attestation: re-verify

                    current_policies = (_TrackedPolicies(values) if conflicted
                                        else values)
                    try:
                        result = constraint_func(current_policies, *args, **kwargs)
                    except Exception:
                        log("ESCALATE", policy_hash, epoch_id, attestation_valid)
                        raise

                    if conflicted and current_policies.read_any(conflicted):
                        log("ESCALATE", policy_hash, epoch_id, attestation_valid)
                        raise PolicyConflictError(
                            "ESCALATE: decision read policy keys with an unresolved "
                            f"concurrent conflict: {sorted(conflicted)}")

                    if not result:
                        gl = (time.perf_counter() - start_time) * 1000
                        log("DENY", policy_hash, epoch_id, attestation_valid)
                        raise GovernanceError(
                            f"DENIED by EHV Invariant (GL: {gl:.4f}ms)")

                    # Decide/execute binding (TLA+ Execute, CheckBinding):
                    # run only under the digest + epoch the decision used.
                    if not self._binding_holds(policy_hash, epoch_id):
                        continue  # stale decision: re-decide

                    res = func(*args, **kwargs)
                    log("PERMIT", policy_hash, epoch_id, attestation_valid)
                    return res

                log("DENY", policy_hash, self._epoch_id, self._epoch_valid)
                raise GovernanceError(
                    "DENIED: policy or epoch changed between decision and "
                    "execution (binding re-check failed)")
            return wrapper
        return decorator

    def get_gbom(self):
        return self.gbom_log.to_json()

    def export_gbom_oscal(self, path: str):
        """Convenience method to export the GBOM log in OSCAL format."""
        self.gbom_log.export_oscal(path)


# Shared engine instance
runtime = EHVEngine()

atexit.register(runtime.enclave.cleanup)
