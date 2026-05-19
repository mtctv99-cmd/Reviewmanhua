"""Batch state machine for the streaming 3-pool narration pipeline.

Tracks the lifecycle state of each batch as it progresses through
V (Vision) → S (Summary) → W (Writer) stages, enforcing valid transitions.
"""

from __future__ import annotations

from enum import Enum


class BatchState(str, Enum):
    """States a batch can be in during pipeline execution."""

    PENDING_V = "pending_v"
    V_RUNNING = "v_running"
    V_DONE_PENDING_S = "v_done_pending_s"
    S_RUNNING = "s_running"
    S_DONE_PENDING_W = "s_done_pending_w"
    W_RUNNING = "w_running"
    COMPLETED = "completed"
    FAILED = "failed"


# Valid state transitions following the pipeline flow:
# PENDING_V -> V_RUNNING -> V_DONE_PENDING_S -> S_RUNNING ->
# S_DONE_PENDING_W -> W_RUNNING -> COMPLETED
# Any running state can also transition to FAILED.
VALID_TRANSITIONS: dict[BatchState, set[BatchState]] = {
    BatchState.PENDING_V: {BatchState.V_RUNNING},
    BatchState.V_RUNNING: {BatchState.V_DONE_PENDING_S, BatchState.FAILED},
    BatchState.V_DONE_PENDING_S: {BatchState.S_RUNNING},
    BatchState.S_RUNNING: {BatchState.S_DONE_PENDING_W, BatchState.FAILED},
    BatchState.S_DONE_PENDING_W: {BatchState.W_RUNNING},
    BatchState.W_RUNNING: {BatchState.COMPLETED, BatchState.FAILED},
}


class InvalidTransitionError(Exception):
    """Raised when an invalid state transition is attempted."""

    def __init__(
        self, batch_index: int, current_state: BatchState, new_state: BatchState
    ) -> None:
        self.batch_index = batch_index
        self.current_state = current_state
        self.new_state = new_state
        super().__init__(
            f"Invalid transition for batch {batch_index}: "
            f"{current_state.value} -> {new_state.value}"
        )


class BatchStateMachine:
    """Tracks state of each batch and enforces valid transitions.

    All batches start in PENDING_V state. The state machine ensures
    batches progress through the pipeline in the correct order.
    """

    def __init__(self) -> None:
        self._states: dict[int, BatchState] = {}

    def get_state(self, batch_index: int) -> BatchState:
        """Return the current state of a batch.

        Batches that haven't been explicitly registered default to PENDING_V.
        """
        return self._states.get(batch_index, BatchState.PENDING_V)

    def can_transition(self, batch_index: int, new_state: BatchState) -> bool:
        """Check whether transitioning batch_index to new_state is valid."""
        current = self.get_state(batch_index)
        allowed = VALID_TRANSITIONS.get(current, set())
        return new_state in allowed

    def transition(self, batch_index: int, new_state: BatchState) -> None:
        """Transition a batch to a new state.

        Raises InvalidTransitionError if the transition is not allowed.
        """
        current = self.get_state(batch_index)
        if not self.can_transition(batch_index, new_state):
            raise InvalidTransitionError(batch_index, current, new_state)
        self._states[batch_index] = new_state
