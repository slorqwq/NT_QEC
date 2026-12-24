# Reducing Measurement Overhead for Near-Term Quantum Error Correction Demonstrations

This repository contains the source code, calibration snapshots, layout search logs, and experimental data supporting the paper:

> **Reducing Measurement Overhead for Near-Term Quantum Error Correction Demonstrations**  
> Pei-Hao Liou, Hsin-Yu Yao, and Ching-Yi Lai (2026)

## Overview

Repeated syndrome measurements are essential for fault-tolerant quantum error correction (QEC), yet long readout durations on superconducting processors can introduce substantial idle errors on data qubits. This repository provides:

1. **Numerical Tradeoff Analysis (`repetition_idle_map.ipynb`)**: Exact maximum a posteriori (MAP) decoding (via tensor network contraction and stratified importance sampling) versus terminal majority-vote (MV) decoding for bit-flip repetition codes under measurement-induced idle errors (reproducing Table IV).
2. **Calibration- and Geometry-Aware Layout Optimization (`qec_beam_search_weighted_amplification_cpu.py`)**: A multi-core CPU beam search algorithm that selects physical qubit chains on a 2D lattice using device calibration metrics and a Manhattan-distance geometric bending penalty (reproducing Appendix A, Tables IX–XI).
3. **QPU–HPC Hybrid Execution Workflow (`main_controller.py`, `circuit_generators.py`, `qec_modules.py`)**: End-to-end circuit generation in Stim, native gate decomposition (`RZ`, `RX`, `CZ`) inside an Amazon Braket `verbatim` block, batched cloud execution on the Rigetti Cepheus-1-108Q processor, and PyMatching / majority-vote decoding.

## Repository Structure

```text
.
├── README.md
├── requirements.txt
├── LICENSE
├── main_controller.py                             # Cloud QPU task submission, batching, and decoding controller
├── circuit_generators.py                          # Reset-free repetition-code Stim circuit generator
├── qec_modules.py                                 # Stim-to-Braket native verbatim transpiler and decoder
├── qec_beam_search_weighted_amplification_cpu.py  # Multi-core weighted beam search for layout selection
├── repetition_idle_map.ipynb                      # MAP vs. terminal MV numerical simulation notebook
├── experiment_results.csv                         # Summary of experimental runs (UTF-8)
├── calibrations/                                  # Rigetti Cepheus-1-108Q calibration snapshots (JSON)
├── search_logs/                                   # Offline beam search results (CSV)
└── tasks/                                         # Verified Stim circuits (.stim) and local Braket schedules (.txt)
```

> **Privacy & Sanitization Note:** Raw AWS Braket task metadata files (`*_aws_meta.json`, `source_done_*.json`, `task_status.log`) containing account-specific ARNs and S3 bucket identifiers are excluded from this public repository.

## Installation

Python 3.10 or higher is recommended. Create a virtual environment and install the required packages:

```bash
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

## Setting Up `.env` for Amazon Braket (Optional)

> **Note:** An `.env` file is **only required** if you plan to submit or query live cloud tasks on Amazon Braket using `main_controller.py`. Offline layout optimization (`qec_beam_search_weighted_amplification_cpu.py`) and numerical simulations (`repetition_idle_map.ipynb`) run locally without AWS credentials.

`main_controller.py` uses `python-dotenv` (`load_dotenv()`) to load AWS credentials from a local `.env` file instead of hardcoding secrets in the source code.

### Steps to Create `.env`

1. In the **repository root directory** (the same folder as `main_controller.py`), create a plain text file named `.env`.
2. Add your AWS IAM credentials and default region to `.env`:

   ```env
   AWS_ACCESS_KEY_ID=your_aws_access_key_id
   AWS_SECRET_ACCESS_KEY=your_aws_secret_access_key
   AWS_DEFAULT_REGION=us-west-1
   ```

   - `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`: Credentials for an AWS IAM user with Amazon Braket permissions.
   - `AWS_DEFAULT_REGION`: Set to `us-west-1` for the Rigetti `Cepheus-1-108Q` QPU (change accordingly if targeting a QPU in another AWS region).
3. Save the file. When you run `python main_controller.py`, `load_dotenv()` will automatically load these variables into the runtime environment.
4. **Security Reminder:** Never commit `.env` to Git or share it publicly. Ensure `.env` is listed in your `.gitignore` file.

## Usage

### 1. Numerical MAP vs. Terminal MV Analysis
Open `repetition_idle_map.ipynb` in Jupyter or VS Code, select the `.venv` kernel, and run all cells.
- Set `QUICK = True` for a fast sanity check.
- Set `QUICK = False` for the full sweep across $d \in \{3, 5, 7, 9\}$ (Table IV).

### 2. Physical Qubit Layout Optimization
Configure the target calibration JSON file, chain length `TARGET_QUBITS` ($2d-1$), `ROUNDS`, `BEAM_WIDTH`, and `BENDING_PENALTY_MULTIPLIER` ($\alpha_{\mathrm{bend}}$) at the top of `qec_beam_search_weighted_amplification_cpu.py`, then run:

```bash
python qec_beam_search_weighted_amplification_cpu.py
```

Baseline parameters reported in Section VI-B of the paper:
- Weights: $W_{\mathrm{2Q}}=0.60$, $W_{\mathrm{RO}}=0.20$, $W_{\mathrm{XT}}=0.20$, $W_{\mathrm{RB}}=0.15$, $W_{T_1}=0.05$, $W_{T_2}=0.05$
- Reference coherence times: $T_{1,\mathrm{ref}}=50\,\mu\mathrm{s}$, $T_{2,\mathrm{ref}}=30\,\mu\mathrm{s}$
- Beam width: $B = 2 \times 10^6$

Search results are appended to `search_logs/<calibration_snapshot>_search_results.csv`.

### 3. Cloud QPU Execution & Decoding
Adjust `QPU_ARN`, `DISTANCE`, `ROUNDS`, `TOTAL_SHOTS`, and `QUBIT_LAYOUT` in `main_controller.py`, then launch the interactive controller:

```bash
python main_controller.py
```

- Select `[1] SUBMIT` to generate the Stim circuit, transpile it into a native verbatim Braket circuit, and submit batched tasks.
- Select `[2] CHECK` to poll pending tasks, download results, decode logical errors, and record summary statistics.

## Experimental Dataset Notes

- The main analysis in the paper (Tables V–VIII, XII, and Figs. 6–8) focuses on the **23 workload-preserving task groups** (3,750,000 total shots) on the Rigetti Cepheus-1-108Q processor, where verbatim compilation preserved all $2d(d-1)$ native CZ gates.
- The `calibrations/` directory includes the calibration snapshots used for the November 19–20 QPU experiments and the offline layout comparisons in Appendix A (Nov. 12, Nov. 18, Dec. 02, and Dec. 03).

## Citation

If you use this code or data in your research, please cite:

```bibtex
@misc{LYL26,
      title={Reducing Measurement Overhead for Near-Term Quantum Error Correction Demonstrations}, 
      author={Pei-Hao Liou and Hsin-Yu Yao and Ching-Yi Lai},
      year={2026},
      eprint={2612.36532},
      archivePrefix={arXiv},
      primaryClass={quant-ph},
      url={https://arxiv.org/abs/2612.36532}, 
}
```

## License

This project is released under the **MIT + NO CLAUDE License (MITNC-1.0)**. See the `LICENSE` file for details.