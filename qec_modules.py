import json
import numpy as np
import stim
import pymatching
from braket.aws import AwsDevice, AwsQuantumTask
from braket.circuits import Circuit as BraketCircuit


# ==========================================
# 步驟 2：轉譯電路 (已加上 Verbatim 與原生展開)
# ==========================================
def convert_stim_to_braket(stim_circuit: stim.Circuit):
    """將 Stim 電路轉譯為 Braket 電路，強制展開為原生閘並套用 Verbatim Box"""
    braket_circ = BraketCircuit()
    meas_sequence = []
    
    # 建立一個用來包裝所有原生閘的核心電路
    verbatim_core = BraketCircuit()
    
    # 收集所有的測量目標，因為 Amazon Braket 必須在 Verbatim Box 外面進行測量
    all_meas_targets = []
    
    for inst in stim_circuit:
        name = inst.name
        
        # 1. 處理 Hadamard 閘 (將其展開成原生的 RZ -> RX -> RZ)
        if name == "H":
            for t in inst.targets_copy():
                q = t.value
                verbatim_core.rz(q, np.pi/2).rx(q, np.pi/2).rz(q, np.pi/2)
                
        # 2. 處理 CNOT 閘 (Rigetti 原生只有 CZ，所以要轉成 H -> CZ -> H)
        elif name == "CX":
            targets = inst.targets_copy()
            for i in range(0, len(targets), 2):
                control = targets[i].value
                target = targets[i+1].value
                
                # Target 做 H
                verbatim_core.rz(target, np.pi/2).rx(target, np.pi/2).rz(target, np.pi/2)
                # 施加 CZ
                verbatim_core.cz(control, target)
                # Target 再做 H
                verbatim_core.rz(target, np.pi/2).rx(target, np.pi/2).rz(target, np.pi/2)
                
        # 3. 處理測量 (先記下來，最後才測)
        elif name == "M":
            for t in inst.targets_copy():
                q = t.value
                meas_sequence.append(q)
                all_meas_targets.append(q)

    if verbatim_core.depth > 0:
        braket_circ.add_verbatim_box(verbatim_core)
        

    return braket_circ, meas_sequence

# ==========================================
# 步驟 3：發送至 QPU (非同步不等待)
# ==========================================
def submit_task_async(braket_circ, qpu_arn, shots):
    """將電路送往 AWS Braket，回傳任務 ARN (不等待執行完畢)"""
    device = AwsDevice(qpu_arn)
    task = device.run(braket_circ, shots=shots)
    return task.id

# ==========================================
# 步驟 4：查詢任務狀態
# ==========================================
def check_task_status(task_arn):
    """根據任務 ARN 查詢 AWS 上的執行狀態"""
    task = AwsQuantumTask(arn=task_arn)
    return task.state()

# ==========================================
# 步驟 5：Pymatching 解碼
# ==========================================
def decode_results(stim_circuit, meas_sequence, results, shots):
    """重組 RAW Data 並進行 MWPM 解碼"""
    dem = stim_circuit.detector_error_model(decompose_errors=True)
    matcher = pymatching.Matching.from_detector_error_model(dem)
    
    measured_qubits = results.measured_qubits if results.measured_qubits else list(range(stim_circuit.num_qubits))
    q_to_col_idx = {q: idx for idx, q in enumerate(measured_qubits)}
    
    chronological_measurements = np.zeros((shots, len(meas_sequence)), dtype=bool)
    for i, q in enumerate(meas_sequence):
        chronological_measurements[:, i] = results.measurements[:, q_to_col_idx[q]]
    
    converter = stim_circuit.compile_m2d_converter()
    detector_events, actual_observables = converter.convert(
        measurements=chronological_measurements, separate_observables=True
    )
    predicted_observables = matcher.decode_batch(detector_events)
    num_errors = np.sum(np.any(predicted_observables != actual_observables, axis=1))
    return num_errors, num_errors / shots
