"""
PDF AIチャット（モジュール分割版）

PDFを取り込み、階層的（親子）チャンクに分割してベクトルDB（ChromaDB）に保存し、
質問に対して「PDF検索（CrossEncoderで再ランキング）」「長期記憶（過去の会話）検索」
「（任意で）Web検索」の結果をGeminiに渡して回答を生成するStreamlitアプリ。

このファイルはUIの組み立てのみを担当し、実処理は各モジュールに委譲している。
- rag_engine.py    : PDF登録・検索・ハイライト画像生成
- memory_store.py  : 長期記憶・チャットスレッドの保存/検索
- llm_client.py    : Gemini呼び出し（リトライ・キャッシュ・Pydantic検証込み）
- guardrails.py    : 簡易プロンプトインジェクション対策
- embeddings.py    : e5モデル用のprefix付き埋め込み
- web_search.py    : DuckDuckGo検索
"""

import base64
import json
import os
import time

import chromadb
import streamlit as st
from sentence_transformers import SentenceTransformer

from config import (
    CHAT_COLLECTION_NAME,
    CHAT_HISTORY_MAX_TOKENS,
    ANSWER_PROMPT_VERSION,
    CHROMA_DB_PATH,
    CHROMA_DISTANCE_METRIC,
    CORE_LOG_FILE,
    DEFAULT_THRESHOLD_LABEL,
    EMBEDDING_MODEL_NAME,
    PDF_CHILD_COLLECTION_NAME,
    PDF_PARENT_COLLECTION_NAME,
    RESOURCE_LOG_INTERVAL_SEC,
    THRESHOLD_OPTIONS,
)
from core_manager import check_core_status, start_core_process
from pc_api_client import CoreApiClientError, request_core_api
from db import init_db
from embeddings import embed_query
from env_validation import validate_environment
from guardrails import check_input_safety
from llm_client import generate_answer_with_tag, is_time_only_query, load_prompt
from logging_setup import get_logger
from memory_store import (
    build_history_text,
    delete_chat_session,
    delete_memory,
    get_grouped_memories,
    load_chat_sessions,
    reset_chat_memory,
    save_chat_sessions,
    search_memory_context,
)
from resource_monitor import ProcessResourceMonitor, get_directory_size_bytes
from tools import get_current_datetime
from tools import delete_memo, reset_memos
from rag_engine import (
    generate_highlighted_images,
    get_registered_documents,
    get_reranker,
    pdf_path_for_hash,
    register_pdf,
    search_pdf_context,
)
from web_search import (
    SEARCH_SITE_OPTIONS,
    format_search_context,
    search_web_ddg_result,
)

logger = get_logger(__name__)
_resource_monitor = ProcessResourceMonitor(RESOURCE_LOG_INTERVAL_SEC)


# ------------------------------------------------------------------
# 初期化
# ------------------------------------------------------------------
@st.cache_resource(show_spinner="モデルとデータベースを初期化しています...")
def init_system():
    """アプリ起動時に一度だけ実行される初期化処理。"""
    validate_environment()  # 必須環境変数をチェック（不足していれば早期にエラー終了）

    init_db()  # answer_cache / memos / chat_sessions用のSQLiteテーブルを用意（Step 2）

    embedding_model = SentenceTransformer(EMBEDDING_MODEL_NAME)
    chroma_client = chromadb.PersistentClient(path=CHROMA_DB_PATH)

    # e5モデルはコサイン類似度前提のため、ベクトル検索する2つのコレクションは
    # hnsw:space=cosine で作成する（親チャンク用はID参照のみなので必須ではないが統一しておく）
    cosine_meta = {"hnsw:space": CHROMA_DISTANCE_METRIC}
    child_collection = chroma_client.get_or_create_collection(name=PDF_CHILD_COLLECTION_NAME, metadata=cosine_meta)
    parent_collection = chroma_client.get_or_create_collection(name=PDF_PARENT_COLLECTION_NAME, metadata=cosine_meta)
    chat_collection = chroma_client.get_or_create_collection(name=CHAT_COLLECTION_NAME, metadata=cosine_meta)

    # リランキング用CrossEncoderもここで読み込んでおく（初回質問時の待ち時間を減らすため）
    get_reranker()

    return embedding_model, child_collection, parent_collection, chat_collection


# ------------------------------------------------------------------
# セッション状態
# ------------------------------------------------------------------
def _new_session_id() -> str:
    return f"session_{int(time.time_ns())}"


def _init_session_state() -> None:
    if "sessions" not in st.session_state:
        st.session_state.sessions = load_chat_sessions()
    if "current_session_id" not in st.session_state:
        st.session_state.current_session_id = _new_session_id()
    if "messages" not in st.session_state:
        st.session_state.messages = []


def _save_current_thread() -> None:
    clean_messages = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
    title = (clean_messages[0]["content"][:15] + "...") if clean_messages else "新規チャット"
    st.session_state.sessions[st.session_state.current_session_id] = {
        "title": title,
        "messages": clean_messages,
    }
    save_chat_sessions({
        st.session_state.current_session_id: st.session_state.sessions[st.session_state.current_session_id]
    })


# ------------------------------------------------------------------
# UI: サイドバー — チャットスレッド
# ------------------------------------------------------------------
def render_thread_sidebar() -> None:
    if st.button("➕ 新しいチャット", type="primary", use_container_width=True):
        st.session_state.current_session_id = _new_session_id()
        st.session_state.messages = []
        st.rerun()

    st.subheader("💬 チャット履歴")
    if not st.session_state.sessions:
        st.caption("履歴はありません")
        return

    for s_id, s_data in reversed(list(st.session_state.sessions.items())):
        title = s_data.get("title", "無題のチャット")
        is_current = s_id == st.session_state.current_session_id
        btn_type = "primary" if is_current else "secondary"

        col_select, col_delete = st.columns([5, 1])
        with col_select:
            if st.button(f"🗨️ {title}", key=f"btn_{s_id}", type=btn_type, use_container_width=True):
                st.session_state.current_session_id = s_id
                st.session_state.messages = s_data.get("messages", [])
                st.rerun()
        with col_delete:
            if st.button("🗑️", key=f"del_{s_id}", help="このスレッドを削除"):
                del st.session_state.sessions[s_id]
                delete_chat_session(s_id)
                if is_current:
                    st.session_state.current_session_id = _new_session_id()
                    st.session_state.messages = []
                st.rerun()


# ------------------------------------------------------------------
# UI: サイドバー — 資料追加・検索設定
# ------------------------------------------------------------------
def _render_search_scope(registered_docs):
    """検索対象PDFのスコープ選択UI。戻り値は source_hash のリスト、または全体検索ならNone。"""
    if not registered_docs:
        return None

    st.caption("🔎 検索範囲")
    scope_mode = st.radio(
        "検索範囲",
        ["登録済みの全PDFから検索", "PDFを指定して検索"],
        index=0,
        label_visibility="collapsed",
    )
    if scope_mode == "登録済みの全PDFから検索":
        return None

    doc_labels = [d["name"] for d in registered_docs]
    doc_hashes = [d["source_hash"] for d in registered_docs]
    selected_labels = st.multiselect(
        "対象PDF（未選択の場合は全体検索になります）",
        options=doc_labels,
        default=doc_labels[:1],
    )
    if not selected_labels:
        return None
    return [doc_hashes[doc_labels.index(label)] for label in selected_labels]


def render_settings(model, child_collection, parent_collection):
    """Web検索トグル・資料追加・検索設定のUIを描画し、設定値を返す"""
    st.subheader("🌐 Web検索機能")
    use_web_search = st.toggle("Web検索を有効にする", value=False)
    selected_site_labels = st.multiselect(
        "検索対象サイト（未選択の場合はWeb全体）",
        options=list(SEARCH_SITE_OPTIONS),
        help="Xや掲示板は、検索エンジンに登録された公開ページだけが対象です。",
    )
    search_sites = tuple(
        site
        for label in selected_site_labels
        for site in SEARCH_SITE_OPTIONS[label]
    )

    st.header("📁 資料追加")
    uploaded_file = st.file_uploader("PDFを選択", type=["pdf"])
    if uploaded_file and st.button("記憶させる"):
        register_pdf(uploaded_file, model, child_collection, parent_collection)
        st.success(f"「{uploaded_file.name}」の処理が完了しました。")
        st.rerun()

    registered_docs = get_registered_documents(parent_collection)

    if registered_docs:
        doc_labels = [f"{d['name']}（{d['max_page'] + 1}ページ）" for d in registered_docs]
        doc_hashes = [d["source_hash"] for d in registered_docs]
        current_hash = st.session_state.get("active_pdf_hash")
        default_idx = doc_hashes.index(current_hash) if current_hash in doc_hashes else 0
        chosen_idx = st.selectbox(
            "📄 プレビュー表示するPDF",
            options=range(len(doc_labels)),
            format_func=lambda i: doc_labels[i],
            index=default_idx,
        )
        st.session_state["active_pdf_hash"] = doc_hashes[chosen_idx]

    search_scope_hashes = _render_search_scope(registered_docs)

    st.divider()
    st.header("⚙️ 設定")
    threshold_label = st.segmented_control(
        "🔍 検索の厳しさ",
        options=list(THRESHOLD_OPTIONS.keys()),
        selection_mode="single",
        default=DEFAULT_THRESHOLD_LABEL,
    )
    threshold = THRESHOLD_OPTIONS[threshold_label or DEFAULT_THRESHOLD_LABEL]
    st.caption("※距離指標をコサインに変更したばかりのため、閾値は実際の挙動を見ながら調整してください。")

    preview_pos = st.segmented_control(
        "📄 PDFの表示位置",
        options=["左", "非表示", "右"],
        default="非表示",
    )
    return use_web_search, threshold, (preview_pos or "非表示"), search_scope_hashes, search_sites


# ------------------------------------------------------------------
# UI: サイドバー — 記憶の管理
# ------------------------------------------------------------------
def render_memory_manager(chat_collection, model) -> None:
    st.info(
        "新しい会話は自動で長期記憶に保存されません。"
        "記憶させたい内容は「覚えておいて」「メモして」と明示してください。"
        "長期記憶は設定された保持上限まで新しいものを残し、古い記憶から整理します。"
        "すでに保存されている長期記憶は、この画面から確認・削除できます。"
    )
    st.warning(
        "長期記憶をリセットすると、過去の会話から保存された記憶がすべて削除されます。"
        "チャット履歴やPDFデータは削除されません。"
    )
    reset_confirmation_version = st.session_state.get(
        "reset_chat_memory_confirmation_version",
        0,
    )
    reset_confirmation_key = (
        f"reset_chat_memory_confirmed_{reset_confirmation_version}"
    )
    reset_confirmed = st.checkbox(
        "長期記憶をすべて削除することを確認しました",
        key=reset_confirmation_key,
    )
    if st.button(
        "🧹 長期記憶をリセット",
        disabled=not reset_confirmed,
        type="secondary",
        use_container_width=True,
    ):
        deleted_count = reset_chat_memory(chat_collection)
        st.session_state["show_undo"] = False
        st.session_state["deleted_backup"] = None
        st.session_state["reset_chat_memory_confirmation_version"] = (
            reset_confirmation_version + 1
        )
        st.success(f"長期記憶をリセットしました（{deleted_count}件削除）。")
        time.sleep(1)
        st.rerun()

    search_query = st.text_input("検索（キーワードを入力）", placeholder="例: Python, 料理")
    grouped_memories = get_grouped_memories(chat_collection, search_query, model)

    items_to_delete = []

    if not grouped_memories:
        st.info("該当する記憶がありません。")
    else:
        st.write("▼ カテゴリごとに確認・削除できます")
        for tag, memories in grouped_memories.items():
            with st.expander(f"📁 {tag} ({len(memories)}件)"):
                selected = st.multiselect(
                    "削除したい記憶を選んでください",
                    options=memories,
                    format_func=lambda x: f"💬 {x[:30]}...",
                    key=f"ms_{tag}",
                )
                if selected:
                    items_to_delete.extend(selected)
                    st.write("**【削除プレビュー】**")
                    for m in selected:
                        st.caption(m)

    if items_to_delete:
        if st.button(f"🗑️ 選択した {len(items_to_delete)} 件の記憶を一括消去", type="primary"):
            backup_data = {"ids": [], "embeddings": [], "documents": [], "metadatas": []}
            for m in items_to_delete:
                results = chat_collection.get(
                    where={"parent_text": m},
                    include=["embeddings", "documents", "metadatas"],
                )
                if results and results["ids"]:
                    backup_data["ids"].extend(results["ids"])
                    backup_data["embeddings"].extend(results["embeddings"])
                    backup_data["documents"].extend(results["documents"])
                    backup_data["metadatas"].extend(results["metadatas"])

            st.session_state["deleted_backup"] = backup_data
            st.session_state["show_undo"] = True

            for m in items_to_delete:
                delete_memory(chat_collection, m)

            st.rerun()

    if st.session_state.get("show_undo", False):
        st.success("記憶をゴミ箱に移動しました。")
        if st.button("↩️ 元に戻す"):
            backup = st.session_state["deleted_backup"]
            if backup and backup["ids"]:
                chat_collection.add(
                    ids=backup["ids"],
                    embeddings=backup["embeddings"],
                    documents=backup["documents"],
                    metadatas=backup["metadatas"],
                )
            st.session_state["show_undo"] = False
            st.session_state["deleted_backup"] = None
            st.toast("復元しました！", icon="🔙")
            time.sleep(2)
            st.rerun()


def render_memo_manager() -> None:
    """SQLiteに保存された通常メモを表示・個別削除・全削除するUI。"""
    from db import get_connection

    st.caption("通常メモ（AI長期記憶とは別の保存データ）")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, text, created_at, done FROM memos ORDER BY id DESC"
        ).fetchall()

    if not rows:
        st.info("保存されている通常メモはありません。")
        return

    options = {
        f"memo_{row['id']} | {'完了' if row['done'] else '未完了'} | {row['text']}": row["id"]
        for row in rows
    }
    selection_version = st.session_state.get("normal_memo_selection_version", 0)
    selection_key = f"selected_normal_memos_{selection_version}"
    selected_labels = st.multiselect(
        "削除する通常メモを選択",
        options=list(options),
        key=selection_key,
    )
    if selected_labels and st.button(
        f"選択した {len(selected_labels)} 件を削除",
        type="secondary",
        use_container_width=True,
    ):
        for label in selected_labels:
            delete_memo(options[label])
        st.session_state["normal_memo_selection_version"] = selection_version + 1
        st.success(f"{len(selected_labels)}件の通常メモを削除しました。")
        st.rerun()

    clear_version = st.session_state.get("reset_normal_memos_version", 0)
    clear_key = f"reset_normal_memos_confirmed_{clear_version}"
    confirmed = st.checkbox(
        "通常メモをすべて削除することを確認しました",
        key=clear_key,
    )
    if st.button(
        "通常メモをすべて削除",
        disabled=not confirmed,
        type="secondary",
        use_container_width=True,
    ):
        deleted_count = reset_memos()
        st.session_state["reset_normal_memos_version"] = clear_version + 1
        st.success(f"通常メモを{deleted_count}件削除しました。")
        st.rerun()


# ------------------------------------------------------------------
# UI: メインエリア
# ------------------------------------------------------------------
def render_pdf_preview(preview_pos: str):
    chat_container = st.container()

    active_hash = st.session_state.get("active_pdf_hash")
    active_path = pdf_path_for_hash(active_hash) if active_hash else None

    if preview_pos != "非表示" and active_path and os.path.exists(active_path):
        col1, col2 = st.columns([1, 1])
        preview_col, chat_container = (col2, col1) if preview_pos == "右" else (col1, col2)

        with preview_col:
            st.markdown("**プレビュー**")
            with open(active_path, "rb") as f:
                bytes_data = f.read()
            base64_pdf = base64.b64encode(bytes_data).decode("utf-8")
            pdf_display = (
                f'<iframe src="data:application/pdf;base64,{base64_pdf}" '
                f'width="100%" height="700" type="application/pdf"></iframe>'
            )
            st.markdown(pdf_display, unsafe_allow_html=True)

    return chat_container


def render_reference_images(images) -> None:
    if not images:
        return
    st.write("---")
    st.write("**🔍 参考ページと該当箇所**")
    cols = st.columns(len(images))
    for idx, img_info in enumerate(images):
        with cols[idx]:
            source = img_info.get("source")
            caption = f"{source} P.{img_info['page_num'] + 1}" if source else f"ページ {img_info['page_num'] + 1}"
            st.caption(caption)
            st.image(img_info["img_bytes"], use_container_width=True)


def render_debug_panel(mem_context, mem_score, threshold, web_context, hit_pages, pdf_context, auto_tag, was_cached, tools_used=None) -> None:
    with st.expander("内部データを確認"):
        if auto_tag:
            st.write(f"**自動タグ:** {auto_tag}")
        if was_cached:
            st.write("**⚡ 完全一致キャッシュから返答しました（API呼び出しなし）**")
        if tools_used:
            st.write(f"**🔧 使用したツール:** {', '.join(tools_used)}（長期記憶・キャッシュへの保存はスキップ）")
        st.write(f"**長期記憶スコア (距離: {mem_score:.2f} / {threshold}未満で採用):**")
        st.write(mem_context)
        st.write("---")
        st.write("**【Web検索結果】**")
        st.write(web_context)
        st.write("---")
        st.write("**【PDFからの抽出データ（リランキング後）】**")
        if hit_pages:
            for idx, p_info in enumerate(hit_pages):
                rerank_score = p_info.get("rerank_score")
                score_text = f" / rerankスコア: {rerank_score:.2f}" if rerank_score is not None else ""
                st.write(f"**📄 ヒット {idx + 1} (ページ {p_info['page_num'] + 1}, 距離: {p_info['distance']:.2f}{score_text}):**")
                st.write(f"**子データ:** {p_info['child_text']}")
        else:
            st.write("PDFからのヒットなし")
        st.write("---")
        st.write("**AIへ渡した親データ（結合版）:**")
        st.write(pdf_context)


# ------------------------------------------------------------------
# 回答生成パイプライン
# ------------------------------------------------------------------
def _build_cache_key(prompt: str, use_web_search: bool, search_scope_hashes, search_sites=()) -> str:
    """回答キャッシュのキーを作る。

    full_prompt（履歴・長期記憶・Web検索結果まで含む最終プロンプト全文）を
    そのままキーにすると、会話が1往復進むだけで履歴部分が変わってしまい
    「同じ質問文ならキャッシュを再利用する」という意図がほぼ機能しなくなる。
    ここでは「同じ質問文・同じWeb検索設定・同じ検索範囲」という、ターンをまたいでも
    変わりにくい単位でキーを作ることで、完全一致キャッシュを名前どおりに機能させる。
    """
    key_obj = {
        "prompt_version": ANSWER_PROMPT_VERSION,
        "q": prompt.strip(),
        "web": bool(use_web_search),
        "scope": sorted(search_scope_hashes) if search_scope_hashes else None,
        "sites": sorted(search_sites) if search_sites else None,
    }
    return json.dumps(key_obj, ensure_ascii=False, sort_keys=True)


def generate_rag_response(prompt, chat_history, model, child_collection, parent_collection, chat_collection, threshold, use_web_search, search_scope_hashes, search_sites=()):
    # 時刻だけを尋ねる質問は検索・LLM・メモ保存を通さず、決定的に処理する。
    # これにより、検索結果や会話履歴に含まれる買い物メモなどが
    # add_memo の判断へ影響する経路自体をなくす。
    if is_time_only_query(prompt):
        return (
            get_current_datetime(),
            [],
            "なし",
            "なし",
            999.0,
            "なし",
            "未分類",
            False,
            False,
            ["get_current_datetime"],
            None,
        )

    query_vector = embed_query(model, prompt)

    pdf_context, hit_pages = search_pdf_context(
        prompt, query_vector, child_collection, parent_collection, threshold, source_hash_filter=search_scope_hashes
    )
    memory_context, mem_score = search_memory_context(query_vector, chat_collection, threshold)
    history_text = build_history_text(chat_history, max_tokens=CHAT_HISTORY_MAX_TOKENS)

    # ------------------------------------------------------------------
    # Web検索の自動フォールバックとエラー制御
    # ------------------------------------------------------------------
    # 手動トグルがON、または「PDFで該当情報が見つからなかった（hit_pagesが空）」場合に自動実行。
    # did_search_web は「実際にWeb検索を行ったか」を呼び出し側（UI）に伝えるためのフラグ。
    # トグルOFFでも自動フォールバックで検索することがあるため、UI側で
    # 「検索した事実」を必ず表示できるように分離して返す。
    did_search_web = use_web_search or (not hit_pages)
    web_search_error = None

    if did_search_web:
        search_result = search_web_ddg_result(prompt, sites=search_sites)
        web_context = format_search_context(search_result)
        if search_result.status == "error":
            web_search_error = search_result.error
    else:
        web_context = "なし"

    full_prompt = load_prompt(
        "answer_system.txt",
        history=history_text if history_text else "なし",
        memory=memory_context,
        pdf_context=pdf_context,
        web_context=web_context,
        question=prompt,
    )
    cache_key = _build_cache_key(prompt, use_web_search, search_scope_hashes, search_sites)
    answer, auto_tag, was_cached, tools_used = generate_answer_with_tag(
        full_prompt,
        cache_key=cache_key,
        use_cache=not did_search_web,
        user_query=prompt,
    )

    return (
        answer, hit_pages, pdf_context, memory_context, mem_score, web_context,
        auto_tag, was_cached, did_search_web, tools_used, web_search_error,
    )


def handle_chat_input(prompt, model, child_collection, parent_collection, chat_collection, threshold, use_web_search, search_scope_hashes, search_sites=()):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    # 簡易ガードレール（追加のAPI呼び出しなしで検知できる範囲のみ）
    safety_warning = check_input_safety(prompt)
    if safety_warning:
        with st.chat_message("assistant"):
            st.warning(safety_warning)
        st.session_state.messages.append({"role": "assistant", "content": safety_warning, "images": []})
        _save_current_thread()
        return

    with st.chat_message("assistant"):
        with st.status("検索中...", expanded=True) as status:
            st.write("回答を作成しています...")

            history_for_ai = st.session_state.messages[:-1]
            (
                answer, hit_pages, pdf_context, mem_context, mem_score,
                web_context, auto_tag, was_cached, did_search_web, tools_used,
                web_search_error,
            ) = generate_rag_response(
                prompt, history_for_ai, model, child_collection, parent_collection,
                chat_collection, threshold, use_web_search, search_scope_hashes,
                search_sites,
            )

            # did_search_web は「トグルON」と「PDFにヒットなしでの自動フォールバック」の
            # 両方を含む。どちらの理由でも、実際にWeb検索した事実は必ずユーザーに見せる
            # （トグルOFFのまま裏で検索されているように見えるのを防ぐ）。
            if did_search_web:
                reason = "" if use_web_search else "（PDFに該当情報が見つからなかったため自動実行）"
                st.write(f"🌐 Webも検索しました{reason}")
            if web_search_error:
                st.warning(f"Web検索に失敗しました。検索結果なしとは異なります: {web_search_error}")

            status.update(label="完了", state="complete", expanded=False)

        pc_tool_labels = {
            "get_pc_system_info": "PC情報を確認",
            "list_pc_files": "PC内のファイル一覧を取得",
            "search_pc_files": "PC内のファイル名を検索",
            "launch_pc_app": "許可済みアプリを起動",
        }
        used_pc_tools = [pc_tool_labels[name] for name in tools_used if name in pc_tool_labels]
        if used_pc_tools:
            st.info(f"🖥️ PC連携を使用しました: {'、'.join(used_pc_tools)}")

        st.markdown(answer)

        generated_images = generate_highlighted_images(hit_pages)
        render_reference_images(generated_images)
        render_debug_panel(mem_context, mem_score, threshold, web_context, hit_pages, pdf_context, auto_tag, was_cached, tools_used)

    st.session_state.messages.append({
        "role": "assistant",
        "content": answer,
        "images": generated_images,
    })

    _save_current_thread()

    if not tools_used:
        logger.info("会話を自動では長期記憶に保存しません。明示的なメモ要求を使用してください。")


def render_chat(model, child_collection, parent_collection, chat_collection, threshold, use_web_search, search_scope_hashes, search_sites, chat_container) -> None:
    with chat_container:
        for message in st.session_state.messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
                render_reference_images(message.get("images"))

        if prompt := st.chat_input("質問を入力してください", key="user_chat_input"):
            handle_chat_input(
                prompt, model, child_collection, parent_collection, chat_collection,
                threshold, use_web_search, search_scope_hashes, search_sites,
            )


def _render_pc_panel(core_status: dict | None) -> None:
    st.subheader("PCと連携")
    if core_status:
        st.success("Jarvis Coreに接続しています。")
    else:
        st.warning("Coreが停止中です。サイドバーから起動するとPC連携を使えます。")

    st.caption(
        "ここではユーザーフォルダー内の一覧・検索、PC情報の確認、"
        "許可済みアプリ（メモ帳・電卓）の起動ができます。"
    )
    st.caption("会話からファイル名を調べる場合、その名前は回答生成のためGeminiに送られます。")

    def show_api_result(action, *args, **kwargs) -> None:
        try:
            result = action(*args, **kwargs)
        except CoreApiClientError as error:
            st.error(str(error))
        except (OSError, ValueError) as error:
            st.error(f"操作を完了できませんでした: {error}")
        else:
            st.session_state["pc_action_result"] = result

    col_info, col_notepad, col_calculator = st.columns(3)
    with col_info:
        if st.button("PC情報を確認", use_container_width=True):
            show_api_result(request_core_api, "GET", "/pc/system")
    with col_notepad:
        if st.button("メモ帳を開く", use_container_width=True):
            show_api_result(request_core_api, "POST", "/pc/apps/notepad")
    with col_calculator:
        if st.button("電卓を開く", use_container_width=True):
            show_api_result(request_core_api, "POST", "/pc/apps/calculator")

    with st.expander("フォルダーの中を見る", expanded=False):
        with st.form("pc_list_files_form"):
            directory = st.text_input(
                "フォルダーのパス",
                placeholder="空欄ならユーザーフォルダー直下",
                key="pc_list_directory",
            )
            list_submitted = st.form_submit_button("一覧を表示")
        if list_submitted:
            params = {"root": directory.strip()} if directory.strip() else None
            show_api_result(request_core_api, "GET", "/pc/files", params=params)

    with st.expander("ファイル名を検索", expanded=False):
        with st.form("pc_search_files_form"):
            pattern = st.text_input("ファイル名（例: *.pdf）", key="pc_search_pattern")
            search_root = st.text_input(
                "検索するフォルダー（空欄ならユーザーフォルダー）",
                key="pc_search_root",
            )
            search_submitted = st.form_submit_button("検索")
        if search_submitted:
            params = {"pattern": pattern.strip()}
            if search_root.strip():
                params["root"] = search_root.strip()
            show_api_result(request_core_api, "GET", "/pc/search", params=params)

    result = st.session_state.get("pc_action_result")
    if result is not None:
        st.json(result)


def main() -> None:
    st.set_page_config(page_title="Jarvis", layout="wide")
    st.title("Jarvis")

    model, child_collection, parent_collection, chat_collection = init_system()
    if _resource_monitor.log_if_due(logger):
        try:
            logger.info(
                "ChromaDB: path=%s size_mb=%.1f records chat_memory=%d pdf_children=%d pdf_parents=%d",
                CHROMA_DB_PATH,
                get_directory_size_bytes(CHROMA_DB_PATH) / (1024 * 1024),
                chat_collection.count(),
                child_collection.count(),
                parent_collection.count(),
            )
        except Exception:
            logger.exception("ChromaDBのレコード数を取得できませんでした。")
    _init_session_state()

    with st.sidebar:
        core_status = check_core_status()
        if core_status:
            uptime_min = round(core_status.get("uptime_sec", 0) / 60, 1)
            st.success(f"🟢 Jarvis Core 起動中（稼働 {uptime_min}分）", icon="✅")
        else:
            st.warning("🔴 Jarvis Core 停止中（自律タスク・PC操作等は利用できません）", icon="⚠️")
            st.caption("Core起動後は、登録済みのスケジュールタスクも動作します。")
            if st.button("Jarvis Coreを起動", key="start_jarvis_core", type="primary"):
                try:
                    process = start_core_process()
                except (OSError, RuntimeError) as error:
                    st.error(
                        f"Coreを起動できませんでした: {error}\n\n"
                        f"詳細ログ: {CORE_LOG_FILE}.launcher.log"
                    )
                else:
                    if process is None:
                        st.info("Jarvis Coreはすでに起動しています。")
                    else:
                        st.success(f"Coreの起動を要求しました（PID {process.pid}）。")
                        st.caption("起動に時間がかかる場合は「状態を再確認」を押してください。")
            if st.button("状態を再確認", key="refresh_jarvis_core"):
                st.rerun()
        st.caption("会話でPC内のファイルを検索すると、ファイル名は回答生成のためGeminiに送信されます。")
        render_thread_sidebar()
        st.divider()
        use_web_search, threshold, preview_pos, search_scope_hashes, search_sites = render_settings(model, child_collection, parent_collection)
        st.divider()
        st.subheader("📝 記憶の管理")
        render_memo_manager()
        st.divider()
        render_memory_manager(chat_collection, model)

    chat_tab, pc_tab = st.tabs(["💬 会話", "🖥️ PC連携"])
    with chat_tab:
        chat_container = render_pdf_preview(preview_pos)
        render_chat(
            model, child_collection, parent_collection, chat_collection, threshold,
            use_web_search, search_scope_hashes, search_sites, chat_container,
        )
    with pc_tab:
        _render_pc_panel(core_status)


if __name__ == "__main__":
    main()