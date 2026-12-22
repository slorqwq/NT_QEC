import stim

def build_no_reset_rep_circuit(d, rounds, p, layout=None):
    """
    建立無重置 (no-reset) 機制的 Repetition Code 迴路 (Circuit-level Noise Model)
    """
    circuit = stim.Circuit()
    num_data = d
    num_ancilla = d - 1
    total_qubits = num_data + num_ancilla
    
    if layout is None:
        layout = list(range(total_qubits))
        
    p_2q = p      
    p_meas = p    
    p_init = p    
    
    circuit.append("R", layout)
    circuit.append("X_ERROR", layout, p_init)
    circuit.append("TICK")
    
    for r in range(rounds):
        for i in range(num_ancilla):
            q_data = layout[i * 2]
            q_anc = layout[i * 2 + 1]
            circuit.append("CX", [q_data, q_anc])
            circuit.append("DEPOLARIZE2", [q_data, q_anc], p_2q)

        circuit.append("TICK")

        for i in range(num_ancilla):
            q_data = layout[i * 2 + 2]
            q_anc = layout[i * 2 + 1]
            circuit.append("CX", [q_data, q_anc])
            circuit.append("DEPOLARIZE2", [q_data, q_anc], p_2q)
            
        circuit.append("TICK")
        

        meas_qubits = [layout[i * 2 + 1] for i in range(num_ancilla)]
        circuit.append("X_ERROR", meas_qubits, p_meas)
        circuit.append("M", meas_qubits)
        
        for i in range(num_ancilla):
            if r == 0:
                rec = [stim.target_rec(-num_ancilla + i)]
            elif r == 1:
                rec = [stim.target_rec(-num_ancilla + i)]
            else:
                rec = [
                    stim.target_rec(-num_ancilla + i),
                    stim.target_rec(-3 * num_ancilla + i)
                ]
            circuit.append("DETECTOR", rec, [i, r, 0])
            
        circuit.append("TICK")
            
    final_data_qubits = [layout[i * 2] for i in range(num_data)]
    circuit.append("X_ERROR", final_data_qubits, p_meas)
    circuit.append("M", final_data_qubits)
    
    for i in range(num_ancilla):
        data_rec_left = stim.target_rec(-num_data + i)
        data_rec_right = stim.target_rec(-num_data + i + 1)
        
        if rounds == 1:
            ancilla_rec = [stim.target_rec(-num_data - num_ancilla + i)]
        else:
            ancilla_rec = [
                stim.target_rec(-num_data - num_ancilla + i),      
                stim.target_rec(-num_data - 2 * num_ancilla + i)   
            ]
            
        rec = [data_rec_left, data_rec_right] + ancilla_rec
        circuit.append("DETECTOR", rec, [i, rounds, 0])
        
    circuit.append("OBSERVABLE_INCLUDE", [stim.target_rec(-num_data)], 0)
    
    return circuit