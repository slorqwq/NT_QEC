import json
import networkx as nx
import time
import math 
import multiprocessing as mp
from functools import partial
import os
import csv
from datetime import datetime

# =========================================================================
# ⚙️ Beam Search 控制面板
# =========================================================================
JSON_FILE = "calibrations/Cepheus-1-108Q_calibration_20261119_132017.json"

TARGET_QUBITS = 17
BEAM_WIDTH = 2000000
ROUNDS = 9


ENABLE_MULTIPROCESSING = True  # 是否開啟多核心加速
CPU_CORES = mp.cpu_count()     # 指定核心數，預設為全核心 (可手動改為例如 4 或 8)
#CPU_CORES = 8

BENDING_PENALTY_MULTIPLIER = 0 # 0 or 1

# 1. T1 / T2 基準值 (Normalization Thresholds)
REF_T1 = 50.0  
REF_T2 = 30.0  

# 2. 2Q 錯誤率硬性門檻 (超過此比例的連線直接捨棄)
MAX_2Q_ERROR_THRESHOLD = 0.50

# 3. 綜合評分權重 
WEIGHT_T1    = 0.05
WEIGHT_T2    = 0.05
WEIGHT_fRB   = 0.15  
WEIGHT_fSRB  = 0.0  
WEIGHT_XTALK = 0.2   
WEIGHT_fRO   = 0.2
WEIGHT_2Q    = 0.6 


# =========================================================================

def get_qubit_coordinates(q_str):
    q = int(q_str)
    row = q // 9
    col = q % 9
    return row, col

def manhattan_distance(q1_str, q2_str):
    r1, c1 = get_qubit_coordinates(q1_str)
    r2, c2 = get_qubit_coordinates(q2_str)
    return abs(r1 - r2) + abs(c1 - c2)

def extract_advanced_metrics(data, node_metrics, edge_metrics):
    if isinstance(data, dict):
        if "oneQubitProperties" in data:
            for q, props in data["oneQubitProperties"].items():
                q = str(q)
                if q not in node_metrics: node_metrics[q] = {}
                if "T1" in props: node_metrics[q]["T1"] = props["T1"]["value"]
                if "T2" in props: node_metrics[q]["T2"] = props["T2"]["value"]
                
                if "oneQubitFidelity" in props:
                    for f in props["oneQubitFidelity"]:
                        f_type = f.get("fidelityType", {}).get("name")
                        if f_type == "RANDOMIZED_BENCHMARKING":
                            node_metrics[q]["fRB"] = f["fidelity"]
                        elif f_type == "SIMULTANEOUS_RANDOMIZED_BENCHMARKING":
                            node_metrics[q]["fSRB"] = f["fidelity"]
                        elif f_type == "READOUT":
                            node_metrics[q]["fRO"] = f["fidelity"]

        for key, val in data.items():
            if isinstance(val, dict) and "twoQubitGateFidelity" in val:
                parts = str(key).split("-")
                if len(parts) == 2:
                    u, v = parts[0], parts[1]
                    edge_key = tuple(sorted([str(u), str(v)]))
                    for item in val["twoQubitGateFidelity"]:
                        if "fidelity" in item:
                            edge_metrics[edge_key] = item["fidelity"]
                            break
            else:
                extract_advanced_metrics(val, node_metrics, edge_metrics)
                
    elif isinstance(data, list):
        for item in data:
            extract_advanced_metrics(item, node_metrics, edge_metrics)

def build_hardware_metrics(json_data):
    node_metrics = {}
    edge_metrics = {}
    
    benchmarks = json_data.get("provider", {}).get("specs", {}).get("benchmarks", [])
    for bm in benchmarks:
        name = bm.get("name")
        for site in bm.get("sites", []):
            site_nodes = site.get("node_ids", [])
            for char in site.get("characteristics", []):
                char_nodes = char.get("node_ids", site_nodes)
                if len(char_nodes) == 1:
                    q = str(char_nodes[0])
                    val = char.get("value")
                    char_name = char.get("name")
                    if val is not None:
                        if q not in node_metrics: node_metrics[q] = {}
                        if name == "randomized_benchmark_simultaneous_1q" and char_name == "fRB":
                            node_metrics[q]["fSRB"] = val
                        elif name == "FreeInversionRecovery" and char_name == "T1":
                            node_metrics[q]["T1"] = val
                        elif name == "FreeInductionDecay" and char_name == "T2":
                            node_metrics[q]["T2"] = val
                            
    extract_advanced_metrics(json_data, node_metrics, edge_metrics)
    return node_metrics, edge_metrics

def get_positional_node_cost(q, index, node_metrics):
    if q not in node_metrics: return float('inf') 
    m = node_metrics[q]
    
    t1 = m.get("T1", 0)
    t2 = m.get("T2", 0)
    frb = m.get("fRB", 0)
    fsrb = m.get("fSRB", 0)
    fro = m.get("fRO", 0)
    
    if t1 == 0 or t2 == 0 or frb == 0 or fsrb == 0 or fro == 0: 
        return float('inf')
    
    t1_penalty = max(0, 1.0 - (t1 * 1e6 / REF_T1))
    t2_penalty = max(0, 1.0 - (t2 * 1e6 / REF_T2))
    gate_error_rb = 1.0 - frb
    gate_error_srb = 1.0 - fsrb
    readout_error = 1.0 - fro
    xtalk = max(0.0, frb - fsrb)
    
    base_cost = (WEIGHT_fRB * gate_error_rb) + (WEIGHT_fSRB * gate_error_srb) + \
                (WEIGHT_XTALK * xtalk) + (WEIGHT_T1 * t1_penalty) + (WEIGHT_T2 * t2_penalty)
    base_cost = base_cost * ROUNDS
    
    if index % 2 == 0:
        return base_cost + (WEIGHT_fRO * readout_error * ROUNDS)
    else:
        return base_cost + (WEIGHT_fRO * readout_error * 1)


           

def calculate_edge_cost(u, v, edge_metrics):
    edge_key = tuple(sorted([str(u), str(v)]))
    if edge_key not in edge_metrics: 
        return float('inf') 
    
    error_2q = 1.0 - edge_metrics[edge_key]
    if error_2q > MAX_2Q_ERROR_THRESHOLD:
        return float('inf')
        
    return error_2q * ROUNDS

def check_spatial_crosstalk_penalty(current_path, candidate_node, node_metrics, is_garnet=False):
    if BENDING_PENALTY_MULTIPLIER == 0 or is_garnet:
        return 0.0
    
    max_penalty = 0.0  
    for past_node in current_path[:-1]:
        dist = manhattan_distance(past_node, candidate_node)
        if dist <= 1:
            m_past = node_metrics.get(past_node, {})
            m_cand = node_metrics.get(candidate_node, {})
            
            xtalk_past = max(0.0, m_past.get("fRB", 0) - m_past.get("fSRB", 0))
            xtalk_cand = max(0.0, m_cand.get("fRB", 0) - m_cand.get("fSRB", 0))
            
            # 計算單次碰撞的懲罰
            current_collision_penalty = BENDING_PENALTY_MULTIPLIER * (xtalk_past + xtalk_cand) 
            
            if current_collision_penalty > max_penalty:
                max_penalty = current_collision_penalty
                
    return max_penalty * ROUNDS


# ==========================================
def expand_beams_worker(beam, valid_nodes, G, edge_metrics, node_metrics, step, is_garnet):
    path, current_cost = beam
    last_node = path[-1]
    expanded_beams = []
    
    for neighbor in G.neighbors(last_node):
        if neighbor in valid_nodes and neighbor not in path:
            e_cost = calculate_edge_cost(last_node, neighbor, edge_metrics)
            n_cost = get_positional_node_cost(neighbor, step, node_metrics)
            
            if e_cost != float('inf') and n_cost != float('inf'):
                crosstalk_cost = check_spatial_crosstalk_penalty(path, neighbor, node_metrics, is_garnet)
                new_cost = current_cost + n_cost + (e_cost * WEIGHT_2Q) + crosstalk_cost
                expanded_beams.append((path + [neighbor], new_cost))
                
    return expanded_beams

def find_best_linear_layout_beam_search(json_file, target_length, beam_width):
    with open(json_file, "r", encoding="utf-8") as f:
        data = json.load(f)
        
    is_garnet = "iqm" in json_file.lower() or "Garnet" in json_file
    node_metrics, edge_metrics = build_hardware_metrics(data)
    connectivity = data.get("paradigm", {}).get("connectivity", {}).get("connectivityGraph", {})
    
    G = nx.Graph()
    for node, neighbors in connectivity.items():
        if "fRO" in node_metrics.get(str(node), {}):
            for neighbor in neighbors:
                G.add_edge(str(node), str(neighbor))
                
    valid_nodes = list(G.nodes())
    
    current_beams = []
    for node in valid_nodes:
        cost = get_positional_node_cost(node, 0, node_metrics)
        if cost != float('inf'):
            current_beams.append(([node], cost))
            
    evaluated_full_paths = 0 
    
    actual_cores = CPU_CORES if ENABLE_MULTIPROCESSING else 1
    if ENABLE_MULTIPROCESSING:
        print(f"⚡ 啟動多核心加速 (使用 {actual_cores} 核心)...")
        pool = mp.Pool(processes=actual_cores)
    else:
        print("🐢 單核心模式執行中...")

    for step in range(1, target_length):
        if ENABLE_MULTIPROCESSING and len(current_beams) > 100: 
            worker_func = partial(
                expand_beams_worker, 
                valid_nodes=valid_nodes, G=G, 
                edge_metrics=edge_metrics, node_metrics=node_metrics, 
                step=step, is_garnet=is_garnet
            )
            results = pool.imap_unordered(worker_func, current_beams, chunksize=1000)
            
            next_beams = []
            for res in results:
                next_beams.extend(res)
        else:
            next_beams = []
            for path, current_cost in current_beams:
                last_node = path[-1]
                for neighbor in G.neighbors(last_node):
                    if neighbor in valid_nodes and neighbor not in path:
                        e_cost = calculate_edge_cost(last_node, neighbor, edge_metrics)
                        n_cost = get_positional_node_cost(neighbor, step, node_metrics)
                        if e_cost != float('inf') and n_cost != float('inf'):
                            crosstalk_cost = check_spatial_crosstalk_penalty(path, neighbor, node_metrics, is_garnet)
                            new_cost = current_cost + n_cost + (e_cost * WEIGHT_2Q) + crosstalk_cost
                            next_beams.append((path + [neighbor], new_cost))
        
        if step == target_length - 1:
            evaluated_full_paths = len(next_beams)
            
        next_beams.sort(key=lambda x: x[1])
        current_beams = next_beams[:beam_width]
        if not current_beams:
            break 

    if ENABLE_MULTIPROCESSING:
        pool.close()
        pool.join()
            
    path_costs = []
    for path, total_cost in current_beams:
        if len(path) == target_length:
            path_costs.append({
                "path": path,
                "cost": total_cost,
            })
            
    stats = {
        "theoretical_total": -1,
        "evaluated_full": evaluated_full_paths
    }
            
    return path_costs, node_metrics, edge_metrics, stats


# ==========================================
def save_search_results_to_csv(json_filepath, best_paths, n_metrics, e_metrics):
    log_dir = os.path.abspath("search_logs")
    os.makedirs(log_dir, exist_ok=True)
    
    base_name = os.path.basename(json_filepath)
    filename_without_ext = os.path.splitext(base_name)[0]
    csv_filename = f"{filename_without_ext}_search_results.csv"
    csv_filepath = os.path.join(log_dir, csv_filename)
    
    file_exists = os.path.exists(csv_filepath)
    
    fieldnames = [
        "Timestamp", "Target_Qubits", "Rounds", "Beam_Width", 
        "Amp_Bending", "W_T1", "W_T2", "W_fRB", "W_fSRB", "W_XTalk", "W_fRO", "W_2Q",
        "Rank", "Total_Cost", "Layout", 
        "Avg_T1_us", "Avg_T2_us", "Avg_fRB", "Avg_fSRB", "Avg_XTalk", "Avg_fRO", "Avg_fCZ",
        "Detail_T1_us", "Detail_T2_us", "Detail_fRB", "Detail_fSRB", "Detail_XTalk", "Detail_fRO", "Detail_fCZ"
    ]
    
    with open(csv_filepath, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
            
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        n = len(best_paths)
        for idx in range(min(1, n)):
            p = best_paths[idx]
            path = p["path"]
            layout_str = str(path)
            
            detail_t1 = []
            detail_t2 = []
            detail_frb = []
            detail_fsrb = []
            detail_fro = []
            detail_xtalk = []
            
            sum_t1 = sum_t2 = sum_frb = sum_fsrb = sum_fro = sum_xtalk = 0
            for q in path:
                m = n_metrics[q]
                frb_val = m.get("fRB", 0)
                fsrb_val = m.get("fSRB", 0)
                
                detail_t1.append(round(m.get("T1", 0) * 1e6, 2))
                detail_t2.append(round(m.get("T2", 0) * 1e6, 2))
                detail_frb.append(round(frb_val, 5))
                detail_fsrb.append(round(fsrb_val, 5))
                detail_fro.append(round(m.get("fRO", 0), 5))
                detail_xtalk.append(round(max(0.0, frb_val - fsrb_val), 5))
                
                sum_t1 += m.get("T1", 0)
                sum_t2 += m.get("T2", 0)
                sum_frb += frb_val
                sum_fsrb += fsrb_val
                sum_fro += m.get("fRO", 0)
                sum_xtalk += max(0.0, frb_val - fsrb_val)
            
            node_count = len(path)
            avg_t1 = (sum_t1 / node_count) * 1e6
            avg_t2 = (sum_t2 / node_count) * 1e6
            avg_frb = sum_frb / node_count
            avg_fsrb = sum_fsrb / node_count
            avg_fro = sum_fro / node_count
            avg_xtalk = sum_xtalk / node_count
            
            detail_fcz = []
            sum_fcz = 0
            edge_count = len(path) - 1
            for i in range(edge_count):
                u, v = path[i], path[i+1]
                edge_key = tuple(sorted([str(u), str(v)]))
                fcz_val = e_metrics.get(edge_key, 0)
                detail_fcz.append(round(fcz_val, 5))
                sum_fcz += fcz_val
                
            avg_fcz = sum_fcz / edge_count if edge_count > 0 else 0
            
            writer.writerow({
                "Timestamp": timestamp,
                "Target_Qubits": TARGET_QUBITS,
                "Rounds": ROUNDS,
                "Beam_Width": BEAM_WIDTH,
                "Amp_Bending": BENDING_PENALTY_MULTIPLIER,
                "W_T1": WEIGHT_T1,
                "W_T2": WEIGHT_T2,
                "W_fRB": WEIGHT_fRB,
                "W_fSRB": WEIGHT_fSRB,
                "W_XTalk": WEIGHT_XTALK,
                "W_fRO": WEIGHT_fRO,
                "W_2Q": WEIGHT_2Q,
                "Rank": idx + 1,
                "Total_Cost": f"{p['cost']:.5e}",
                "Layout": layout_str,
                "Avg_T1_us": f"{avg_t1:.2f}",
                "Avg_T2_us": f"{avg_t2:.2f}",
                "Avg_fRB": f"{avg_frb*100:.3f}%",
                "Avg_fSRB": f"{avg_fsrb*100:.3f}%",
                "Avg_XTalk": f"{avg_xtalk*100:.3f}%",
                "Avg_fRO": f"{avg_fro*100:.3f}%",
                "Avg_fCZ": f"{avg_fcz*100:.3f}%",
                "Detail_T1_us": str(detail_t1),
                "Detail_T2_us": str(detail_t2),
                "Detail_fRB": str(detail_frb),
                "Detail_fSRB": str(detail_fsrb),
                "Detail_XTalk": str(detail_xtalk),
                "Detail_fRO": str(detail_fro),
                "Detail_fCZ": str(detail_fcz)
            })
    print(f"\n💾 [紀錄成功] 本次搜尋參數、最佳佈局與各實體詳細數值已儲存至:\n   -> {csv_filepath}")

if __name__ == "__main__":
    mp.freeze_support()
    
    print(f"🚀 啟動綜合加權 Beam Search... 目標: {TARGET_QUBITS} 顆")
    t_start = time.time()
    best_paths, n_metrics, e_metrics, stats = find_best_linear_layout_beam_search(JSON_FILE, TARGET_QUBITS, BEAM_WIDTH)
    t_end = time.time()
    
    print("\n=========================================================")
    print(f" 📊 搜索效率與路徑覆蓋率分析 (耗時 {t_end - t_start:.2f} 秒)")
    print("=========================================================")
    print(f"  - 🔍 Beam Search 實際進入決賽評估 : {stats['evaluated_full']:,} 條")
        
    print("\n=========================================================")
    print(f" 🎯 尋找 {TARGET_QUBITS}-Qubit 實體最佳路徑結果")
    print("=========================================================")
    
    if not best_paths:
        print(f"❌ 找不到可用連線。")
    else:
        n = len(best_paths)
        sections = [
            ("🌟 第一名 (最佳配置，無弱點且綜合分數最高)", list(range(min(1, n)))),
        ]
        
        for title, indices in sections:
            print(f"\n{title}")
            print("-" * 65)
            for idx in indices:
                p = best_paths[idx]
                path = p["path"]
                layout_str = " , ".join(path)
                
                sum_t1 = sum_t2 = sum_frb = sum_fsrb = sum_fro = sum_xtalk = 0
                for q in path:
                    m = n_metrics[q]
                    frb_val = m.get("fRB", 0)
                    fsrb_val = m.get("fSRB", 0)
                    
                    sum_t1 += m.get("T1", 0)
                    sum_t2 += m.get("T2", 0)
                    sum_frb += frb_val
                    sum_fsrb += fsrb_val
                    sum_fro += m.get("fRO", 0)
                    sum_xtalk += max(0.0, frb_val - fsrb_val)
                
                node_count = len(path)
                avg_t1 = (sum_t1 / node_count) * 1e6
                avg_t2 = (sum_t2 / node_count) * 1e6
                avg_frb = sum_frb / node_count
                avg_fsrb = sum_fsrb / node_count
                avg_fro = sum_fro / node_count
                avg_xtalk = sum_xtalk / node_count
                
                sum_fcz = 0
                edge_count = len(path) - 1
                for i in range(edge_count):
                    u, v = path[i], path[i+1]
                    edge_key = tuple(sorted([str(u), str(v)]))
                    sum_fcz += e_metrics.get(edge_key, 0)
                avg_fcz = sum_fcz / edge_count if edge_count > 0 else 0
                
                print(f"排名 {idx+1}: [ {layout_str} ]")
                print(f"   ➤ 總 Cost (含不對稱測量與加權) : {p['cost']:.5e}")
                print(f"   ➤ 該佈局 7 大物理參數平均表現 :")
                print(f"      - [1Q] T1     平均 : {avg_t1:.2f} us")
                print(f"      - [1Q] T2     平均 : {avg_t2:.2f} us")
                print(f"      - [1Q] fRB    平均 : {avg_frb*100:.3f}% (Err: {(1-avg_frb)*100:.3f}%)")
                print(f"      - [1Q] fSRB   平均 : {avg_fsrb*100:.3f}% (Err: {(1-avg_fsrb)*100:.3f}%)")
                print(f"      - [1Q] XTalk  敏感 : {avg_xtalk*100:.3f}%")
                print(f"      - [1Q] fRO    平均 : {avg_fro*100:.3f}% (Err: {(1-avg_fro)*100:.3f}%)")
                print(f"      - [2Q] fCZ    平均 : {avg_fcz*100:.3f}% (Err: {(1-avg_fcz)*100:.3f}%)")
                
        # 寫入 CSV 紀錄
        save_search_results_to_csv(JSON_FILE, best_paths, n_metrics, e_metrics)
