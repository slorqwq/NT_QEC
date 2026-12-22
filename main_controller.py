import os
import glob
import json
import csv
import stim
from datetime import datetime
from dotenv import load_dotenv
from braket.aws import AwsQuantumTask

from circuit_generators import build_no_reset_rep_circuit
from qec_modules import (
    convert_stim_to_braket, 
    submit_task_async, check_task_status, decode_results
)

load_dotenv()

# ==========================================
# 總控設定區
# ==========================================
QPU_ARN = "arn:aws:braket:us-west-1::device/qpu/rigetti/Cepheus-1-108Q"



TOTAL_SHOTS = int(5e4) #Cepheus           
MAX_SHOTS_PER_TASK = int(5e4) #Cepheus  
DISTANCE = 3
ROUNDS = 3
#=================================================================
QUBIT_LAYOUT =  [ 81 , 90 , 99 , 100 , 101 ]
Note_layout = " "

EXPORT_BRAKET_CIRCUIT = True

LOG_FILE = "task_status.log"
RESULTS_CSV_FILE = "experiment_results.csv"  

os.makedirs("tasks", exist_ok=True)

def write_log(message):
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_entry = f"[{current_time}] {message}\n"
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(log_entry)
    print(log_entry.strip())

def append_result_to_csv(record_dict):
    """功能 3：將解碼結果寫入硬碟 CSV 檔中"""
    file_exists = os.path.exists(RESULTS_CSV_FILE)
    fieldnames = [
        "timestamp", "group_id", "qpu", "d", "rounds", 
        "qubits", "max_qubits_index", "total_shots", 
        "total_errors", "logical_error_rate", "layout_mode", "layout", "Note_layout"
    ]
    with open(RESULTS_CSV_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(record_dict)

def run_submit_phase():
    """階段一：生成、轉譯、自動分批發送任務"""
    expected_qubits = 2 * DISTANCE - 1
    

    if QUBIT_LAYOUT is not None:
        if len(QUBIT_LAYOUT) != expected_qubits:
            print(f"❌ 錯誤：d={DISTANCE} 需要 {expected_qubits} 顆 Qubit，但 LAYOUT 給了 {len(QUBIT_LAYOUT)} 顆。")
            return
        layout_mode = "Manual"
        actual_layout = QUBIT_LAYOUT
        num_qubits = len(QUBIT_LAYOUT)
    else:
        layout_mode = "Auto (Braket Managed)"
        actual_layout = list(range(expected_qubits))
        num_qubits = expected_qubits

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    stim_file = f"tasks/circuit_d{DISTANCE}_r{ROUNDS}_{ts}.stim"
    meta_file = f"tasks/meta_d{DISTANCE}_r{ROUNDS}_{ts}.json"
    svg_file = f"tasks/circuit_d{DISTANCE}_r{ROUNDS}_{ts}.svg"

    qpu_name = QPU_ARN.split('/')[-1]
    

    write_log(f"開始生成電路 (批次號: {ts}) | 目標 QPU: {qpu_name} | 模式: {layout_mode}")
    if layout_mode == "Manual":
        write_log(f"  -> 指定 Qubit Layout: {actual_layout}")
    else:
        write_log("  -> 採用相對邏輯編號交由 Braket 平台自動映射 Layout")
    
    stim_circ = build_no_reset_rep_circuit(d=DISTANCE, rounds=ROUNDS, p=0.001, layout=actual_layout)
    max_num_qubits = stim_circ.num_qubits - 1

    with open(stim_file, "w") as f:
        f.write(str(stim_circ))
        
    with open(svg_file, "w", encoding="utf-8") as f:
        f.write(str(stim_circ.diagram("timeline-svg")))
    write_log(f"已匯出 SVG 電路圖: {svg_file}")
    
    braket_circ, meas_sequence = convert_stim_to_braket(stim_circ)

    # --- 新增：匯出 Braket 電路排程 ---
    if EXPORT_BRAKET_CIRCUIT:
        braket_txt_file = f"tasks/circuit_d{DISTANCE}_r{ROUNDS}_{ts}_braket.txt"
        with open(braket_txt_file, "w", encoding="utf-8") as f:
            f.write(f"Circuit Depth (總深度): {braket_circ.depth}\n")
            f.write(f"Qubit Count (使用數量): {braket_circ.qubit_count}\n")
            f.write("-" * 60 + "\n")
            f.write(str(braket_circ))  
        write_log(f"🔍 已匯出 Braket 電路排程與深度分析至: {braket_txt_file}")
    # -----------------------------------
    
    task_arns = []
    shots_distribution = []
    remaining_shots = TOTAL_SHOTS
    
    write_log(f"準備發送任務... (總需求: {TOTAL_SHOTS}, 單次上限: {MAX_SHOTS_PER_TASK})")
    
    while remaining_shots > 0:
        current_shots = min(remaining_shots, MAX_SHOTS_PER_TASK)
        arn = submit_task_async(braket_circ, QPU_ARN, current_shots)
        
        task_arns.append(arn)
        shots_distribution.append(current_shots)
        remaining_shots -= current_shots
        
        write_log(f"  -> 已送出子任務: {current_shots} shots | ARN結尾: {arn.split('/')[-1]}")
    
    task_meta = {
        "task_arns": task_arns,                  
        "shots_distribution": shots_distribution, 
        "total_shots": TOTAL_SHOTS,
        "meas_sequence": meas_sequence,
        "stim_file": stim_file,
        "d": DISTANCE,       
        "rounds": ROUNDS,
        "qubits": num_qubits,
        "max_qubits": max_num_qubits,
        "qpu": QPU_ARN,
        "layout_mode": layout_mode,
        "layout": actual_layout,
        "Note_layout": Note_layout
    }
    with open(meta_file, "w") as f:
        json.dump(task_meta, f, indent=2)
        
    write_log(f"✅ 任務全數送出完畢！共拆分為 {len(task_arns)} 個子任務。")
    write_log(f"任務紀錄已存於: {meta_file}")

def run_check_and_decode_phase():
    """階段二：掃描資料夾，查詢所有進行中的任務並合併解碼"""
    pending_tasks = glob.glob("tasks/meta_*.json")
    
    if not pending_tasks:
        write_log("目前沒有需要查詢的進行中任務。")
        return

    write_log(f"找到 {len(pending_tasks)} 筆待查詢紀錄，開始檢查...")

    for meta_file in pending_tasks:
        with open(meta_file, "r") as f:
            task_meta = json.load(f)

        task_arns = task_meta.get("task_arns", [task_meta.get("task_arn")] if "task_arn" in task_meta else [])
        shots_dist = task_meta.get("shots_distribution", [task_meta.get("shots")] if "shots" in task_meta else [])
        
        if not task_arns:
            continue
            
        stim_file = task_meta["stim_file"]
        d = task_meta.get("d", "?")
        rounds = task_meta.get("rounds", "?")
        qubits = task_meta.get("qubits", "?") 
        max_qubits = task_meta.get("max_qubits", "?") 
        total_shots = task_meta.get("total_shots", sum(shots_dist))
        layout_mode = task_meta.get("layout_mode", "Manual" if "layout" in task_meta else "Unknown")
        layout_val = task_meta.get("layout", [])
        saved_note = task_meta.get("Note_layout", "Unknown")
        
        qpu_arn_saved = task_meta.get("qpu", "Unknown")
        qpu_name = qpu_arn_saved.split('/')[-1] if qpu_arn_saved != "Unknown" else "Unknown"
        
        all_completed = True
        any_failed = False
        
        for arn in task_arns:
            status = check_task_status(arn)
            if status in ["FAILED", "CANCELLED"]:
                any_failed = True
            elif status != "COMPLETED":
                all_completed = False

        short_id = task_arns[0].split('/')[-1][:8] + "..." 
        
        if any_failed:
            write_log(f"❌ 任務群組 [{short_id}] 中有部分執行失敗，請登入 AWS Console 檢查。")
            error_file = meta_file.replace("meta_", "error_")
            os.rename(meta_file, error_file)
            
        elif all_completed:
            write_log(f"✅ 任務群組 [{short_id}] (共 {len(task_arns)} 子任務) 已全數完成！開始合併下載與解碼...")
            
            stim_circ = stim.Circuit.from_file(stim_file)
            total_errors = 0
            
            for arn, shots in zip(task_arns, shots_dist):
                task = AwsQuantumTask(arn=arn)
                results = task.result()
                
                num_errors, _ = decode_results(
                    stim_circ, task_meta["meas_sequence"], results, shots
                )
                total_errors += num_errors
                
            p_logical = total_errors / total_shots
            
  
            log_str = (
                f"解碼結果 [{short_id}]:\n"
                f"    ➤ QPU: {qpu_name}\n"
                f"    ➤ 參數: d={d} | rounds={rounds} | qubits={qubits} | max qubits index={max_qubits}\n"
                f"    ➤ 統計: total_shots={total_shots} | 總錯誤數={total_errors} | 邏輯錯誤率={p_logical:.5e}\n"
                f"    ➤ 模式: {layout_mode} 備註: {saved_note}"
            )
            if layout_mode == "Manual":
                log_str += f"\n    ➤ Layout: {layout_val}"
                
            write_log(log_str)
            
     
            csv_record = {
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "group_id": short_id,
                "qpu": qpu_name,
                "d": d,
                "rounds": rounds,
                "qubits": qubits,
                "max_qubits_index": max_qubits,
                "total_shots": total_shots,
                "total_errors": total_errors,
                "logical_error_rate": f"{p_logical:.5e}",
                "layout_mode": layout_mode,
                "layout": str(layout_val),
                "Note_layout": saved_note
            }
            append_result_to_csv(csv_record)
            write_log(f"  -> 已將統計數據追加存入本機: {RESULTS_CSV_FILE}")
            
            task_meta["total_errors"] = int(total_errors)
            task_meta["logical_error_rate"] = float(p_logical)
            task_meta["completed_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            done_file = meta_file.replace("meta_", "done_")
            with open(done_file, "w") as f:
                json.dump(task_meta, f, indent=2)
            os.remove(meta_file)
            
            write_log(f"已將紀錄檔歸檔為: {done_file}\n")
            
        else:
            write_log(f"⏳ 任務群組 [{short_id}] 仍在排隊或執行中，請稍後再試。")

if __name__ == "__main__":
    print("========================================================")
    print("  AWS Braket QEC Task Controller (Auto-Batching Enabled)")
    print("========================================================")
    print("Please select an action:")
    print("[1] SUBMIT - Generate circuit and submit new tasks to AWS")
    print("[2] CHECK  - Scan, query, and decode all pending tasks")
    print("[0] EXIT   - Exit program")
    print("========================================================")

    while True:
        choice = input("👉 Enter option (0/1/2): ").strip()
        
        if choice == '1':
            print("\n" + "-"*40)
            run_submit_phase()
            break
        elif choice == '2':
            print("\n" + "-"*40)
            run_check_and_decode_phase()
            break
        elif choice == '0':
            print("Exited program.")
            break
        else:
            print("❌ Invalid input. Please enter 0, 1, or 2.")
    