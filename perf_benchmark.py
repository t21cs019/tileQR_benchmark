import subprocess
import os
import re
import csv
from pathlib import Path


# ==========================================
# 設定エリア
# ==========================================
plasmatest_bin = "/home/sv-ryo/Workspace/Library/Plasma/bin/plasmatest"
result_base_dir = Path("/home/sv-ryo/Workspace/Work/tileQR_benchmark/result_perf")

# 行列サイズ
dim = 4096

# nb と ib の範囲設定
nb_values = range(20, 512 + 1, 4)
ib_min = 8
ib_step = 4

# perfで計測するイベント
perf_events = [
    "cycles",
    "instructions",
    "cache-references",
    "cache-misses",
    "L1-dcache-loads",
    "L1-dcache-load-misses",
    "LLC-loads",
    "LLC-load-misses"
]

# ==========================================
# 1. ベンチマーク実行フェーズ
# ==========================================
print(f"🚀 ベンチマークを開始します (Matrix Size: {dim})")
print(f"📁 結果保存先: {result_base_dir}")

logs_dir = result_base_dir / "logs"
os.makedirs(result_base_dir, exist_ok=True)
os.makedirs(logs_dir, exist_ok=True)


# perfの出力を英語・カンマ区切りなしにするための環境変数
env = os.environ.copy()
env["LC_ALL"] = "C"

for nb in nb_values:
    # ib は nb の半分までステップごとに回す
    ib_values = range(ib_min, nb // 2 + 1, ib_step)
    
    for ib in ib_values:
        # 結果ディレクトリ作成 (d4096_nb256_ib64 形式)
        dir_name = f"d{dim}_nb{nb}_ib{ib}"
        result_dir = logs_dir / dir_name
        result_dir.mkdir(exist_ok=True)
        
        log_file_path = result_dir / "perf_log.txt"

        # すでにログがある場合はスキップする機能
        if log_file_path.exists():
            print(f"⏩ Skipping {dir_name} (Log exists)")
            continue

        # コマンド構築
        # perf stat -e <events> <executable> <args>
        perf_path = "/usr/lib/linux-tools/6.8.0-88-generic/perf"
        
        cmd = [
            perf_path, "stat",
            "-e", ",".join(perf_events),
            plasmatest_bin,
            "dgeqrf",
            f"--dim={dim}",
            f"--nb={nb}",
            f"--ib={ib}"
        ]

        print(f"Running: {dir_name} ...", end=" ", flush=True)

        try:
            with open(log_file_path, "w") as log_file:
                # stdoutとstderrを両方ログファイルに書き込む
                subprocess.run(cmd, stdout=log_file, stderr=subprocess.STDOUT, env=env, check=True)
            print("Done ✅")
        except subprocess.CalledProcessError as e:
            print(f"Error ❌ (Code {e.returncode})")

# ==========================================
# 2. 集計フェーズ (CSV作成)
# ==========================================
print("\n📊 ログを集計してCSVを作成します...")

csv_file_path = result_base_dir / "summary_perf.csv"

# CSVのヘッダー定義
headers = [
    "Directory", "N", "nb", "ib", 
    "Gflop/s", "Time(sec)", "Status"
] + perf_events + ["L2_Hit_Rate_Approx(%)"]

# 正規表現パターンの準備
# perfの数値抽出用
perf_patterns = {
    event: re.compile(rf"^\s*([\d,]+)\s+{event}") for event in perf_events
}

# --- 修正箇所 ---
# plasmatestの結果行抽出用
# strip()後の行に対してマッチさせるため、行頭の空白(\s+)を削除し、^ (行頭) を指定
# 数値部分も指数表記 (e-18など) に対応できるよう [\d\.e\-\+]+ に変更
plasma_pattern = re.compile(r"^(pass|fail)\s+[\d\.e\-\+]+\s+([\d\.e\-\+]+)\s+([\d\.e\-\+]+)")
# ----------------

rows = []

# ディレクトリを走査
result_dirs = sorted([d for d in logs_dir.iterdir() if d.is_dir()])

for result_dir in result_dirs:
    log_file = result_dir / "perf_log.txt"
    if not log_file.exists():
        continue

    # パラメータをディレクトリ名から解析
    match_dir = re.match(r"d(\d+)_nb(\d+)_ib(\d+)", result_dir.name)
    if match_dir:
        n_val, nb_val, ib_val = match_dir.groups()
    else:
        n_val, nb_val, ib_val = ("", "", "")

    # データ格納用辞書
    row_data = {
        "Directory": result_dir.name,
        "N": n_val,
        "nb": nb_val,
        "ib": ib_val,
        "Status": "Unknown",
        "Gflop/s": "",
        "Time(sec)": ""
    }
    for event in perf_events:
        row_data[event] = ""

    # ログファイルを読み込んで解析
    with open(log_file, "r") as f:
        for line in f:
            line = line.strip() # ここで行頭・行末の空白が消える
            
            # 1. plasmatestの結果行を探す
            plasma_match = plasma_pattern.match(line)
            if plasma_match:
                status, time_val, gflops_val = plasma_match.groups()
                row_data["Status"] = status
                row_data["Time(sec)"] = time_val
                row_data["Gflop/s"] = gflops_val
                continue

            # 2. perfの各イベント行を探す
            for event, pattern in perf_patterns.items():
                match = pattern.search(line)
                if match:
                    # カンマを除去して数値化
                    num_str = match.group(1).replace(",", "")
                    row_data[event] = num_str

    # L2ヒット率の近似計算
    try:
        l1_miss = float(row_data["L1-dcache-load-misses"])
        llc_load = float(row_data["LLC-loads"])
        if l1_miss > 0:
            l2_hit_rate = (l1_miss - llc_load) / l1_miss * 100
            row_data["L2_Hit_Rate_Approx(%)"] = f"{l2_hit_rate:.2f}"
        else:
            row_data["L2_Hit_Rate_Approx(%)"] = "0"
    except (ValueError, KeyError):
        row_data["L2_Hit_Rate_Approx(%)"] = ""

    rows.append(row_data)

# CSV書き出し
if rows:
    with open(csv_file_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    print(f"✅ 集計完了: {csv_file_path}")
else:
    print("⚠️ 有効なログファイルが見つかりませんでした。")
