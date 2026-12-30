"""
定数・設定値をまとめたモジュール。

「プロンプトの外出し」と同じ発想で、コード全体に散らばりがちなマジックナンバー・
設定値を1箇所に集約している。値を調整したいときはこのファイルだけ見ればよい。
"""

from pathlib import Path
from dotenv import load_dotenv

from path_utils import (
     get_chroma_db_path,
     get_core_log_file_path,
     get_db_path,
     get_log_file_path,
     get_pid_file_path,
     get_pdf_dir,
     get_prompts_dir,
)
from settings import load_settings

load_dotenv()
SETTINGS = load_settings()

# ------------------------------------------------------------------
# パス関連（path_utils.py 経由で解決）
# ------------------------------------------------------------------
PDF_DIR = str(get_pdf_dir())
CHROMA_DB_PATH = str(get_chroma_db_path())
DB_PATH = str(get_db_path())
LOG_FILE = str(get_log_file_path())
CORE_LOG_FILE = str(get_core_log_file_path())
CORE_PID_FILE = str(get_pid_file_path())
PROMPTS_DIR = str(get_prompts_dir())

# ------------------------------------------------------------------
# モデル関連
# ------------------------------------------------------------------
EMBEDDING_MODEL_NAME = "intfloat/multilingual-e5-small"
# 2026年8月時点ではGemini 3系（例: gemini-3.5-flash）も利用可能。
# 関数呼び出しの精度を上げたい場合は切り替えを検討してください（要動作確認）。
GEMINI_MODEL_NAME = SETTINGS.gemini_model_name
ANSWER_PROMPT_VERSION = "2026-12-30-source-trust-v6"

# multilingual-e5 系モデルは "query: " / "passage: " のプレフィックスを付けて
# 埋め込みを取ることが公式に推奨されている。付けないと検索精度が本来より落ちる。
EMBEDDING_QUERY_PREFIX = "query: "
EMBEDDING_PASSAGE_PREFIX = "passage: "

# 検索結果の再ランキングに使うCrossEncoder（sentence-transformersに同梱、追加課金なし）
RERANK_MODEL_NAME = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"

# ------------------------------------------------------------------
# ChromaDBコレクション名
# ------------------------------------------------------------------
PDF_CHILD_COLLECTION_NAME = "modular_rag_children_db"
PDF_PARENT_COLLECTION_NAME = "modular_rag_parents_db"
CHAT_COLLECTION_NAME = "chat_memory_db_v2"  # v2: e5プレフィックス+コサイン距離化に伴い名称を変更
# （コレクションの距離指標(hnsw:space)は作成時に固定され、同名の既存コレクションを
#  get_or_create_collectionで開くと古い設定のまま再利用されてしまうため、
#  コサイン距離への移行に合わせてコレクション名を変えて確実に新設定で作り直す。
#  ＝この更新を適用すると、過去に保存した長期記憶は一度リセットされます。）

# e5はコサイン類似度で学習・評価されているモデルなので、Chroma側の距離指標も
# コサインに合わせる（未指定だとChromaのデフォルトであるL2距離になってしまう）。
CHROMA_DISTANCE_METRIC = "cosine"

# ------------------------------------------------------------------
# チャンク分割
# ------------------------------------------------------------------
PARENT_CHUNK_SIZE = 1000
CHILD_CHUNK_SIZE = 200
PARENT_CHUNK_OVERLAP = 100   # 親チャンクの境界で文脈が途切れるのを防ぐための重複幅
CHILD_CHUNK_OVERLAP = 40     # 子チャンクも同様に少し重ねて検索漏れを減らす
MIN_CHUNK_LENGTH = 20        # 短すぎるチャンクを弾く閾値

# ------------------------------------------------------------------
# 検索関連
# ------------------------------------------------------------------
PDF_SEARCH_OVERFETCH = 12        # リランキング前に多めに取得する件数
PDF_SEARCH_MAX_PARENTS = 3       # 採用するユニークな親チャンクの上限
MEMORY_SEARCH_N_RESULTS = 2      # 長期記憶から拾う件数（以前は1件のみだった）

THRESHOLD_OPTIONS = {"厳重 (0.2)": 0.2, "標準 (0.3)": 0.3, "緩め (0.5)": 0.5}
DEFAULT_THRESHOLD_LABEL = "標準 (0.3)"
# 距離指標をL2→コサインに変更したため、この閾値が実際に効いているかは
# 手元のデータで再確認してください（コサイン距離は0〜2のレンジで、
# 似た文書同士は概ね0.1〜0.4程度に収まることが多いです）。

# ------------------------------------------------------------------
# チャット履歴（トークン基準）
# ------------------------------------------------------------------
CHAT_HISTORY_MAX_TOKENS = 1500  # 直近の会話履歴として渡す概算トークン数の上限
CHAT_HISTORY_MAX_MESSAGES = 20  # 念のための件数上限（暴走防止）

# ------------------------------------------------------------------
# 図表ページのマルチモーダル解析
# ------------------------------------------------------------------
MULTIMODAL_BATCH_SIZE = 8        # 何ページ分をまとめて1回のAPI呼び出しにするか
MULTIMODAL_MAX_PARALLEL_BATCHES = 3  # バッチ呼び出しを同時に何本まで並列化するか
# 画像・図形要素があっても、通常のテキスト抽出でこの文字数以上取れていれば
# 「ロゴ程度の埋め込み画像」とみなしGemini Visionには回さない（コスト削減）。
TEXT_SUFFICIENCY_THRESHOLD_CHARS = 200

# ------------------------------------------------------------------
# Gemini API 呼び出しの安定化
# ------------------------------------------------------------------
RETRY_MAX_ATTEMPTS = 4
RETRY_BASE_DELAY_SEC = 2.0   # 指数バックオフの初期待機秒数（2, 4, 8, 16...）
RETRY_MAX_DELAY_SEC = 30.0

# ------------------------------------------------------------------
# 長期記憶
# ------------------------------------------------------------------
MEMORY_CONTEXT_MAX_CHARS = 800  # 1件あたりの保存文字数の上限（ノイズ肥大化を防ぐ簡易対策）

# ------------------------------------------------------------------
# Jarvis Core（常駐プロセス）
# ------------------------------------------------------------------
CORE_HEARTBEAT_INTERVAL_SEC = SETTINGS.core_heartbeat_interval_sec
RESOURCE_LOG_INTERVAL_SEC = SETTINGS.resource_log_interval_sec
CORE_TASK_NAME = "JarvisCore"         # Windowsタスクスケジューラ上のタスク名

# Rolling log retention shared by the UI and Core processes.
LOG_MAX_BYTES = SETTINGS.log_max_bytes
LOG_BACKUP_COUNT = SETTINGS.log_backup_count
MEMORY_MAX_CONVERSATIONS = SETTINGS.memory_max_conversations
ANSWER_CACHE_TTL_SEC = SETTINGS.answer_cache_ttl_sec

# ------------------------------------------------------------------
# Jarvis Core ⇔ UI 間のローカルAPI
# ------------------------------------------------------------------
CORE_API_HOST = SETTINGS.core_api_host
CORE_API_PORT = SETTINGS.core_api_port
CORE_API_BASE_URL = SETTINGS.core_api_base_url
CORE_API_TIMEOUT_SEC = SETTINGS.core_api_timeout_sec
CORE_API_STARTUP_TIMEOUT_SEC = SETTINGS.core_api_startup_timeout_sec
CORE_API_POLL_INTERVAL_SEC = SETTINGS.core_api_poll_interval_sec
CORE_API_TOKEN_FILE = str(Path(__file__).resolve().parent / ".jarvis_core_api_token")

# ブラウザ操作はサイト単位の許可リストで制限する。値は許可するパスの接頭辞。
ALLOWED_BROWSER_SITES = {
    "github.com": ("/",),
    "gitlab.com": ("/",),
    "stackoverflow.com": ("/",),
    "google.com": ("/",),
    "calendar.google.com": ("/",),
    "docs.google.com": ("/",),
    "drive.google.com": ("/",),
    "microsoft.com": ("/",),
    "outlook.office.com": ("/",),
    "onedrive.live.com": ("/",),
    "notion.so": ("/",),
    "slack.com": ("/",),
    "teams.microsoft.com": ("/",),
    "wikipedia.org": ("/",),
    "developer.mozilla.org": ("/",),
    "docs.python.org": ("/",),
    "pypi.org": ("/",),
    "localhost": ("/",),
}

# ------------------------------------------------------------------
# ツール呼び出し（関数呼び出し）
# ------------------------------------------------------------------
TOOL_CALL_MAX_ITERATIONS = 5  # 1回の回答生成で許容するツール呼び出しの往復回数の上限（暴走防止）