from __future__ import annotations

"""Minimal ONNX protobuf builder used by Experiment 047.

This module intentionally does not depend on the ``onnx`` Python package.  It
constructs the small standard-ONNX subset required by the reference MLP using
protobuf descriptors with the exact ONNX wire field numbers.  The resulting
bytes are ordinary ONNX ``ModelProto`` payloads and are consumed by the real
ONNX Runtime in the worker.

It is *not* a general ONNX implementation.  Keeping the builder tiny makes the
experiment self-contained while the inference runtime remains a separately
maintained third-party engine.
"""

import struct
from functools import lru_cache
from typing import Iterable, Sequence

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory


FLOAT = 1
REFERENCE_OPSET = 18
REFERENCE_IR_VERSION = 8


def _field(msg, name: str, number: int, field_type: int, *, repeated: bool = False, type_name: str = ""):
    f = msg.field.add()
    f.name = name
    f.number = number
    f.label = (
        descriptor_pb2.FieldDescriptorProto.LABEL_REPEATED
        if repeated else descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
    )
    f.type = field_type
    if type_name:
        f.type_name = type_name
    return f


@lru_cache(maxsize=1)
def _classes():
    fd = descriptor_pb2.FileDescriptorProto()
    fd.name = "vdnc_minimal_onnx.proto"
    fd.package = "onnxmin"
    fd.syntax = "proto2"

    dim = fd.message_type.add(); dim.name = "TensorShapeDimension"
    _field(dim, "dim_value", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT64)

    shape = fd.message_type.add(); shape.name = "TensorShapeProto"
    _field(shape, "dim", 1, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.TensorShapeDimension")

    tensor_type = fd.message_type.add(); tensor_type.name = "TypeProtoTensor"
    _field(tensor_type, "elem_type", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT32)
    _field(tensor_type, "shape", 2, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           type_name=".onnxmin.TensorShapeProto")

    type_proto = fd.message_type.add(); type_proto.name = "TypeProto"
    _field(type_proto, "tensor_type", 1, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           type_name=".onnxmin.TypeProtoTensor")

    value_info = fd.message_type.add(); value_info.name = "ValueInfoProto"
    _field(value_info, "name", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(value_info, "type", 2, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           type_name=".onnxmin.TypeProto")

    tensor = fd.message_type.add(); tensor.name = "TensorProto"
    _field(tensor, "dims", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT64, repeated=True)
    _field(tensor, "data_type", 2, descriptor_pb2.FieldDescriptorProto.TYPE_INT32)
    _field(tensor, "name", 8, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(tensor, "raw_data", 9, descriptor_pb2.FieldDescriptorProto.TYPE_BYTES)

    node = fd.message_type.add(); node.name = "NodeProto"
    _field(node, "input", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING, repeated=True)
    _field(node, "output", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING, repeated=True)
    _field(node, "name", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(node, "op_type", 4, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(node, "domain", 7, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)

    graph = fd.message_type.add(); graph.name = "GraphProto"
    _field(graph, "node", 1, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.NodeProto")
    _field(graph, "name", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(graph, "initializer", 5, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.TensorProto")
    _field(graph, "input", 11, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.ValueInfoProto")
    _field(graph, "output", 12, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.ValueInfoProto")

    opset = fd.message_type.add(); opset.name = "OperatorSetIdProto"
    _field(opset, "domain", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(opset, "version", 2, descriptor_pb2.FieldDescriptorProto.TYPE_INT64)

    model = fd.message_type.add(); model.name = "ModelProto"
    _field(model, "ir_version", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT64)
    _field(model, "producer_name", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(model, "producer_version", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(model, "domain", 4, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(model, "model_version", 5, descriptor_pb2.FieldDescriptorProto.TYPE_INT64)
    _field(model, "graph", 7, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           type_name=".onnxmin.GraphProto")
    _field(model, "opset_import", 8, descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
           repeated=True, type_name=".onnxmin.OperatorSetIdProto")

    pool = descriptor_pool.DescriptorPool()
    pool.Add(fd)
    names = [
        "ModelProto", "GraphProto", "NodeProto", "TensorProto", "ValueInfoProto",
        "TypeProto", "TypeProtoTensor", "TensorShapeProto", "TensorShapeDimension",
        "OperatorSetIdProto",
    ]
    return {
        name: message_factory.GetMessageClass(pool.FindMessageTypeByName(f"onnxmin.{name}"))
        for name in names
    }


def _tensor(name: str, dims: Sequence[int], values: Iterable[float]):
    TensorProto = _classes()["TensorProto"]
    message = TensorProto()
    message.name = name
    message.data_type = FLOAT
    message.dims.extend(int(d) for d in dims)
    flat = tuple(float(v) for v in values)
    expected = 1
    for dim in dims:
        expected *= int(dim)
    if len(flat) != expected:
        raise ValueError(f"tensor {name!r} has {len(flat)} values, expected {expected}")
    message.raw_data = struct.pack("<" + "f" * len(flat), *flat)
    return message


def _value_info(name: str, dims: Sequence[int]):
    ValueInfoProto = _classes()["ValueInfoProto"]
    out = ValueInfoProto()
    out.name = name
    out.type.tensor_type.elem_type = FLOAT
    for size in dims:
        d = out.type.tensor_type.shape.dim.add()
        d.dim_value = int(size)
    return out


def build_mlp_model(
    *,
    w1_row_major_6x4: Sequence[float],
    b1_6: Sequence[float],
    w2_row_major_2x6: Sequence[float],
    b2_2: Sequence[float],
) -> bytes:
    """Build a standard ONNX 4→6→2 MLP with Tanh activation.

    The incoming weight layout matches PyTorch ``Linear`` ([out, in]).  ONNX
    MatMul expects [in, out], so both weight matrices are transposed when
    encoded as initializers.
    """
    if len(w1_row_major_6x4) != 24 or len(b1_6) != 6 or len(w2_row_major_2x6) != 12 or len(b2_2) != 2:
        raise ValueError("reference MLP dimensions must be 4→6→2")

    w1 = [float(w1_row_major_6x4[o * 4 + i]) for i in range(4) for o in range(6)]
    w2 = [float(w2_row_major_2x6[o * 6 + i]) for i in range(6) for o in range(2)]

    ModelProto = _classes()["ModelProto"]
    model = ModelProto()
    model.ir_version = REFERENCE_IR_VERSION
    model.producer_name = "vdnc-vm-reference"
    model.producer_version = "047"
    model.domain = "org.vdnc.reference"
    model.model_version = 1
    imp = model.opset_import.add(); imp.domain = ""; imp.version = REFERENCE_OPSET

    graph = model.graph
    graph.name = "vdnc_reference_mlp_4_6_2"
    graph.input.add().CopyFrom(_value_info("input", (1, 4)))
    graph.output.add().CopyFrom(_value_info("output", (1, 2)))
    graph.initializer.add().CopyFrom(_tensor("W1", (4, 6), w1))
    graph.initializer.add().CopyFrom(_tensor("B1", (6,), b1_6))
    graph.initializer.add().CopyFrom(_tensor("W2", (6, 2), w2))
    graph.initializer.add().CopyFrom(_tensor("B2", (2,), b2_2))

    def node(op_type: str, inputs: Sequence[str], outputs: Sequence[str], name: str):
        n = graph.node.add()
        n.input.extend(inputs); n.output.extend(outputs); n.name = name; n.op_type = op_type

    node("MatMul", ("input", "W1"), ("mm1",), "fc1_matmul")
    node("Add", ("mm1", "B1"), ("z1",), "fc1_bias")
    node("Tanh", ("z1",), ("hidden",), "tanh")
    node("MatMul", ("hidden", "W2"), ("mm2",), "fc2_matmul")
    node("Add", ("mm2", "B2"), ("output",), "fc2_bias")
    return model.SerializeToString(deterministic=True)


def build_identity_model() -> bytes:
    """Tiny loader-owned ONNX model used only to preload ONNX Runtime."""
    ModelProto = _classes()["ModelProto"]
    model = ModelProto()
    model.ir_version = REFERENCE_IR_VERSION
    model.producer_name = "vdnc-vm-preload"
    imp = model.opset_import.add(); imp.domain = ""; imp.version = REFERENCE_OPSET
    graph = model.graph; graph.name = "vdnc_preload_identity"
    graph.input.add().CopyFrom(_value_info("input", (1, 1)))
    graph.output.add().CopyFrom(_value_info("output", (1, 1)))
    n = graph.node.add(); n.input.append("input"); n.output.append("output"); n.name = "identity"; n.op_type = "Identity"
    return model.SerializeToString(deterministic=True)


def inspect_model(payload: bytes) -> dict:
    """Parse the wire-compatible subset and return a strict reference summary."""
    ModelProto = _classes()["ModelProto"]
    model = ModelProto()
    model.ParseFromString(payload)
    graph = model.graph
    initializers = {
        t.name: {
            "dims": tuple(int(x) for x in t.dims),
            "data_type": int(t.data_type),
            "raw_bytes": len(t.raw_data),
        }
        for t in graph.initializer
    }
    return {
        "ir_version": int(model.ir_version),
        "opsets": tuple((str(o.domain), int(o.version)) for o in model.opset_import),
        "graph_name": str(graph.name),
        "nodes": tuple((str(n.name), str(n.op_type), tuple(n.input), tuple(n.output)) for n in graph.node),
        "initializers": initializers,
        "inputs": tuple(str(v.name) for v in graph.input),
        "outputs": tuple(str(v.name) for v in graph.output),
    }



def evaluate_reference_mlp(payload: bytes, inputs: Sequence[float]) -> tuple[float, float]:
    """Evaluate the frozen graph in pure Python for artifact-construction tests only.

    This is deliberately *not* an inference backend.  Experiment 047 counts
    engine execution only when the real ONNX Runtime worker runs.  The helper
    merely catches transposition/serialization mistakes before shipping bytes.
    """
    import math
    if len(inputs) != 4:
        raise ValueError("reference MLP requires four inputs")
    ModelProto = _classes()["ModelProto"]
    model = ModelProto(); model.ParseFromString(payload)
    tensors = {t.name: t for t in model.graph.initializer}

    def floats(name: str) -> tuple[float, ...]:
        t = tensors[name]
        if len(t.raw_data) % 4:
            raise ValueError(f"initializer {name} has invalid raw_data")
        return struct.unpack("<" + "f" * (len(t.raw_data) // 4), t.raw_data)

    w1 = floats("W1"); b1 = floats("B1"); w2 = floats("W2"); b2 = floats("B2")
    hidden = []
    for out_index in range(6):
        acc = b1[out_index]
        for in_index in range(4):
            acc += float(inputs[in_index]) * w1[in_index * 6 + out_index]
        hidden.append(math.tanh(acc))
    out = []
    for out_index in range(2):
        acc = b2[out_index]
        for in_index in range(6):
            acc += hidden[in_index] * w2[in_index * 2 + out_index]
        out.append(float(acc))
    return out[0], out[1]

def validate_reference_mlp(payload: bytes) -> dict:
    summary = inspect_model(payload)
    if summary["ir_version"] != REFERENCE_IR_VERSION:
        raise ValueError("unexpected ONNX IR version")
    if ("", REFERENCE_OPSET) not in summary["opsets"]:
        raise ValueError("reference ONNX opset missing")
    expected_ops = ("MatMul", "Add", "Tanh", "MatMul", "Add")
    if tuple(row[1] for row in summary["nodes"]) != expected_ops:
        raise ValueError("reference ONNX graph operators changed")
    expected_initializers = {
        "W1": ((4, 6), 96),
        "B1": ((6,), 24),
        "W2": ((6, 2), 48),
        "B2": ((2,), 8),
    }
    for name, (dims, raw_bytes) in expected_initializers.items():
        row = summary["initializers"].get(name)
        if row is None or row["dims"] != dims or row["data_type"] != FLOAT or row["raw_bytes"] != raw_bytes:
            raise ValueError(f"reference ONNX initializer {name} changed")
    if summary["inputs"] != ("input",) or summary["outputs"] != ("output",):
        raise ValueError("reference ONNX I/O names changed")
    return summary


__all__ = [
    "FLOAT", "REFERENCE_IR_VERSION", "REFERENCE_OPSET",
    "build_identity_model", "build_mlp_model", "evaluate_reference_mlp", "inspect_model", "validate_reference_mlp",
]
