"""Topic planning: rotates subjects daily and walks each subject's syllabus in order.

State is persisted in state.json so the agent never repeats a lesson.
When a syllabus is exhausted, the LLM is asked to propose the next advanced topic.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

SUBJECT_TITLES = {
    "kafka": "Apache Kafka",
    "confluent": "Confluent Kafka",
    "kubernetes": "Kubernetes",
    "flink": "Apache Flink",
}

SYLLABUS: dict[str, list[str]] = {
    "kafka": [
        "What is Apache Kafka and why event streaming matters",
        "Topics, partitions and offsets explained",
        "Producers: keys, partitioning and acks",
        "Consumers and consumer groups",
        "Brokers, replication, ISR and leader election",
        "KRaft mode: Kafka without ZooKeeper",
        "Delivery semantics: at-most-once, at-least-once, exactly-once",
        "Idempotent producers and transactions",
        "Log retention, compaction and tiered storage",
        "Kafka Connect fundamentals",
        "Kafka Streams basics: KStream and KTable",
        "Kafka Streams stateful ops: aggregations, joins and windows",
        "Consumer rebalancing and the cooperative sticky assignor",
        "Tuning producer throughput: batching, linger.ms and compression",
        "Monitoring Kafka: key JMX metrics and consumer lag",
        "Securing Kafka: TLS, SASL and ACLs",
        "Designing topic and partition strategy for scale",
        "Kafka share groups (queues for Kafka)",
    ],
    "confluent": [
        "Confluent Platform vs Confluent Cloud vs Apache Kafka",
        "Getting started with Confluent Cloud: clusters, environments, API keys",
        "Schema Registry: Avro, Protobuf and JSON Schema",
        "Schema evolution and compatibility modes",
        "Fully managed connectors in Confluent Cloud",
        "ksqlDB: streams, tables and push/pull queries",
        "Flink SQL on Confluent Cloud",
        "Tableflow: Kafka topics as Iceberg/Delta tables",
        "Stream Governance: lineage, catalog and data quality rules",
        "Cluster Linking and multi-region replication",
        "Confluent for Kubernetes (CFK) operator",
        "RBAC and security in Confluent Cloud",
        "Confluent CLI and Terraform provider for automation",
        "Cost optimisation on Confluent Cloud",
    ],
    "kubernetes": [
        "Kubernetes architecture: control plane and nodes",
        "Pods, ReplicaSets and Deployments",
        "Services: ClusterIP, NodePort, LoadBalancer",
        "ConfigMaps and Secrets",
        "Persistent Volumes, PVCs and StorageClasses",
        "StatefulSets for stateful workloads like Kafka",
        "Ingress and the Gateway API",
        "Resource requests, limits and QoS classes",
        "Liveness, readiness and startup probes",
        "Horizontal Pod Autoscaler and KEDA",
        "Namespaces, RBAC and ServiceAccounts",
        "Helm charts in 5 minutes",
        "Operators and Custom Resource Definitions",
        "Running Kafka on Kubernetes with Strimzi",
        "Network Policies",
        "Debugging pods with kubectl like a pro",
        "Rolling updates, rollbacks and deployment strategies",
    ],
    "flink": [
        "What is Apache Flink? Stream processing fundamentals",
        "Flink architecture: JobManager, TaskManagers and slots",
        "DataStream API: sources, transformations, sinks",
        "Event time, processing time and watermarks",
        "Windows: tumbling, sliding, session",
        "Keyed state and state backends (RocksDB)",
        "Checkpoints, savepoints and exactly-once",
        "Kafka source and sink connectors in Flink",
        "Flink SQL and the Table API",
        "Joins in Flink: regular, interval and temporal",
        "Flink on Kubernetes with the Flink Kubernetes Operator",
        "Backpressure: detecting and fixing it",
        "Complex Event Processing (CEP) with Flink",
        "Tuning parallelism and scaling Flink jobs",
        "Flink vs Kafka Streams: when to use which",
    ],
}


class Curriculum:
    def __init__(self, state_path: Path, subjects: list[str]):
        self.state_path = state_path
        self.subjects = subjects
        self.state = self._load()

    def _load(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text())
        return {"next_subject_index": 0, "done": {s: [] for s in SYLLABUS}, "episodes": []}

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2))

    def already_posted_today(self) -> bool:
        today = date.today().isoformat()
        return any(e["date"] == today and e.get("published") for e in self.state["episodes"])

    def next_topic(self, subject: str | None = None) -> tuple[str, str | None, int]:
        """Returns (subject, topic_or_None, episode_number). None topic => let LLM pick."""
        if subject is None:
            subject = self.subjects[self.state["next_subject_index"] % len(self.subjects)]
        done = self.state["done"].setdefault(subject, [])
        remaining = [t for t in SYLLABUS.get(subject, []) if t not in done]
        topic = remaining[0] if remaining else None
        episode_no = len(done) + 1
        return subject, topic, episode_no

    def history(self, subject: str) -> list[str]:
        return list(self.state["done"].get(subject, []))

    def record(self, subject: str, topic: str, episode: dict, advance: bool) -> None:
        self.state["done"].setdefault(subject, []).append(topic)
        self.state["episodes"].append(episode)
        if advance:
            self.state["next_subject_index"] = (self.state["next_subject_index"] + 1) % len(self.subjects)
        self.save()
