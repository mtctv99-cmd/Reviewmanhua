"""StateGraph Assembly, Routing, and Execution Engine for 5-Station Narration.

Supports standard LangGraph if installed, AND provides a built-in zero-dependency
NativeStateGraph runner with identical topology, execution semantics, loop-back
repair cycles, and SQLite checkpointing.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Callable, Optional

from app_backend.narration.graph_state import (
    NarrationGraphState,
)
from app_backend.narration.station_nodes import (
    logic_station_node,
    memory_manager_node,
    qc_router,
    qc_station_node,
    repair_station_node,
    vision_station_node,
    writer_station_node,
)

logger = logging.getLogger("MKStudio.Narration.Graph")

START = "__start__"
END = "__end__"


# ── SQLite Checkpoint Storage ───────────────────────────────────────────────


class SqliteCheckpointer:
    """Lightweight SQLite-backed checkpointer for persistent graph state."""

    def __init__(self, db_path: str | Path = ":memory:"):
        self.db_path = str(db_path)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS narration_checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_id INTEGER NOT NULL,
                    node_name TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (thread_id, checkpoint_id)
                )
                """)
            conn.commit()

    def save(
        self,
        thread_id: str,
        checkpoint_id: int,
        node_name: str,
        state: dict[str, Any] | NarrationGraphState,
    ) -> None:
        # Serialize state safely (stripping non-serializable objects)
        safe_copy = {}
        for k, v in state.items():
            if k == "character_bible":
                if hasattr(v, "to_dict"):
                    safe_copy[k] = v.to_dict()
                elif isinstance(v, dict):
                    safe_copy[k] = v
                else:
                    safe_copy[k] = str(v)
            elif k == "unlocked_characters":
                safe_copy[k] = list(v) if isinstance(v, (set, list)) else []
            elif k in ("evidences", "logic_guidance", "qc_report"):
                # Use string or repr for metadata
                safe_copy[k] = str(v)
            else:
                try:
                    json.dumps(v)
                    safe_copy[k] = v
                except Exception:
                    safe_copy[k] = str(v)

        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO narration_checkpoints (thread_id, checkpoint_id, node_name, state_json)
                VALUES (?, ?, ?, ?)
                """,
                (thread_id, checkpoint_id, node_name, json.dumps(safe_copy, ensure_ascii=False)),
            )
            conn.commit()

    def load_latest(self, thread_id: str) -> dict[str, Any] | None:
        with self._get_conn() as conn:
            row = conn.execute(
                """
                SELECT state_json FROM narration_checkpoints
                WHERE thread_id = ?
                ORDER BY checkpoint_id DESC LIMIT 1
                """,
                (thread_id,),
            ).fetchone()
            if row:
                return json.loads(row["state_json"])
        return None


# ── Zero-Dependency NativeStateGraph Runner ─────────────────────────────────


class NativeStateGraph:
    """Bulletproof zero-dependency runner implementing StateGraph topology.

    Executes the exact 5-station topology with conditional routing,
    loop-back repair cycles (up to MAX_RETRIES = 2), and step checkpointing.
    """

    def __init__(self, state_schema: type = NarrationGraphState):
        self.state_schema = state_schema
        self.nodes: dict[str, Callable[..., Any]] = {}
        self.edges: dict[str, str] = {}
        self.conditional_edges: dict[str, tuple[Callable[[Any], str], dict[str, str]]] = {}
        self.checkpointer: Optional[SqliteCheckpointer] = None

    def add_node(self, name: str, fn: Callable[..., Any]) -> None:
        self.nodes[name] = fn

    def add_edge(self, source: str, target: str) -> None:
        self.edges[source] = target

    def add_conditional_edges(
        self,
        source: str,
        path: Callable[[Any], str],
        path_map: dict[str, str],
    ) -> None:
        self.conditional_edges[source] = (path, path_map)

    def compile(self, checkpointer: Optional[SqliteCheckpointer] = None) -> NativeStateGraph:
        self.checkpointer = checkpointer
        return self

    async def ainvoke(
        self,
        initial_state: NarrationGraphState,
        config: dict[str, Any] | None = None,
    ) -> NarrationGraphState:
        """Asynchronously execute graph from START to END."""
        state = dict(initial_state)
        current_node = self.edges.get(START, "vision_station")
        step = 0
        thread_id = str((config or {}).get("configurable", {}).get("thread_id", "default_thread"))

        while current_node != END and current_node is not None:
            node_fn = self.nodes.get(current_node)
            if not node_fn:
                logger.error("Node '%s' not found in graph", current_node)
                break

            logger.debug("Executing node: %s (step %d)", current_node, step)

            # Execute node function (support sync or async, with or without config)
            try:
                sig = inspect.signature(node_fn)
                if len(sig.parameters) >= 2:
                    call_res = node_fn(state, config)
                else:
                    call_res = node_fn(state)

                if inspect.isawaitable(call_res):
                    updates = await call_res
                else:
                    updates = call_res

                if isinstance(updates, dict):
                    state.update(updates)
            except Exception as exc:
                logger.exception("Error in node %s: %s", current_node, exc)
                state["error"] = str(exc)
                break

            # Save checkpoint
            step += 1
            if self.checkpointer:
                try:
                    self.checkpointer.save(thread_id, step, current_node, state)
                except Exception as exc:
                    logger.warning("Checkpoint save failed: %s", exc)

            # Determine next node
            if current_node in self.conditional_edges:
                router_fn, path_map = self.conditional_edges[current_node]
                route_key = router_fn(state)
                current_node = path_map.get(route_key, END)
            else:
                current_node = self.edges.get(current_node, END)

        return state  # type: ignore[return-value]

    def invoke(
        self,
        initial_state: NarrationGraphState,
        config: dict[str, Any] | None = None,
    ) -> NarrationGraphState:
        """Synchronously execute graph."""
        return asyncio.run(self.ainvoke(initial_state, config))


# ── StateGraph Builder ──────────────────────────────────────────────────────


def build_narration_graph(
    checkpointer: Optional[Any] = None,
    *,
    use_native: bool = False,
) -> Any:
    """Construct and compile the 5-Station Narration Engine StateGraph.

    Topology:
        START -> vision_station -> logic_station -> writer_station -> qc_station
        qc_station -> conditional(qc_router) -> {
            "repair_station": repair_station,
            "memory_manager": memory_manager
        }
        repair_station -> qc_station (loop-back)
        memory_manager -> END
    """
    # 1. Check if LangGraph is available in the environment and requested
    if not use_native:
        try:
            from langgraph.graph import END as LG_END
            from langgraph.graph import START as LG_START
            from langgraph.graph import StateGraph as LGStateGraph

            builder = LGStateGraph(NarrationGraphState)

            # Register Nodes
            builder.add_node("vision_station", vision_station_node)
            builder.add_node("logic_station", logic_station_node)
            builder.add_node("writer_station", writer_station_node)
            builder.add_node("qc_station", qc_station_node)
            builder.add_node("repair_station", repair_station_node)
            builder.add_node("memory_manager", memory_manager_node)

            # Linear Edges
            builder.add_edge(LG_START, "vision_station")
            builder.add_edge("vision_station", "logic_station")
            builder.add_edge("logic_station", "writer_station")
            builder.add_edge("writer_station", "qc_station")

            # Conditional Edge from QC
            builder.add_conditional_edges(
                "qc_station",
                qc_router,
                {
                    "repair_station": "repair_station",
                    "memory_manager": "memory_manager",
                },
            )

            # Loop-back and termination
            builder.add_edge("repair_station", "qc_station")
            builder.add_edge("memory_manager", LG_END)

            if checkpointer:
                return builder.compile(checkpointer=checkpointer)
            return builder.compile()
        except ImportError:
            logger.info("langgraph not installed, using native StateGraph engine")

    # 2. Use zero-dependency NativeStateGraph
    native_graph = NativeStateGraph(NarrationGraphState)

    native_graph.add_node("vision_station", vision_station_node)
    native_graph.add_node("logic_station", logic_station_node)
    native_graph.add_node("writer_station", writer_station_node)
    native_graph.add_node("qc_station", qc_station_node)
    native_graph.add_node("repair_station", repair_station_node)
    native_graph.add_node("memory_manager", memory_manager_node)

    native_graph.add_edge(START, "vision_station")
    native_graph.add_edge("vision_station", "logic_station")
    native_graph.add_edge("logic_station", "writer_station")
    native_graph.add_edge("writer_station", "qc_station")

    native_graph.add_conditional_edges(
        "qc_station",
        qc_router,
        {
            "repair_station": "repair_station",
            "memory_manager": "memory_manager",
        },
    )

    native_graph.add_edge("repair_station", "qc_station")
    native_graph.add_edge("memory_manager", END)

    sqlite_cp = SqliteCheckpointer(checkpointer) if isinstance(checkpointer, (str, Path)) else None
    return native_graph.compile(checkpointer=sqlite_cp)


async def run_narration_batch(
    state: NarrationGraphState,
    graph: Any = None,
    config: dict[str, Any] | None = None,
) -> NarrationGraphState:
    """Execute one batch through the narration StateGraph engine."""
    if graph is None:
        graph = build_narration_graph()

    if hasattr(graph, "ainvoke"):
        return await graph.ainvoke(state, config=config)
    elif hasattr(graph, "invoke"):
        return await asyncio.to_thread(graph.invoke, state, config=config)
    raise RuntimeError(f"Unsupported graph object: {type(graph)}")
