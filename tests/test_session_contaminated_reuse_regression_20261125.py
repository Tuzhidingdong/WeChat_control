import hashlib
import json
from pathlib import Path

from scripts.translation_context import (
    CONTEXT_SCHEMA_VERSION,
    advance_prefix_context_in_memory,
    build_initial_prefix_context,
    compute_semantic_context_sha256,
    compute_session_chain_sha256,
    init_or_load_translation_context,
    mark_session_contaminated,
    save_pre_chunk_snapshot,
    update_context_after_verified_chunk,
    verify_chunk_context_compatibility,
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_chain_step(entries: list[dict], chunk_id: str, out_sha: str, sid: str, msg_id: str) -> tuple[list[dict], dict]:
    new_entries = list(entries) + [{
        "chunk_id": chunk_id,
        "output_sha256": out_sha,
        "session_id": sid,
        "last_message_id": msg_id,
    }]
    chain = {
        "entries": new_entries,
        "dirty": False,
        "last_message_id": msg_id,
        "last_output_sha256": out_sha,
        "last_chunk_id": chunk_id,
        "chain_sha256": compute_session_chain_sha256(new_entries, mode="continued_session"),
    }
    return new_entries, chain


def _setup_run1_chain(tdir: Path):
    ctx = init_or_load_translation_context(
        tdir,
        bundle={"title": "Test Paper", "doi": "10.1000/test"},
        source_text="full_source",
    )
    prefix = build_initial_prefix_context(ctx, asset_name="body")
    sid = "ses_shared_001"
    entries: list[dict] = []
    chains: dict[str, dict] = {}
    records: list[dict] = []

    chunks = [
        ("body_0002_aaa", "Source chunk 2 about OER.", "译文块2关于OER。"),
        ("body_0003_bbb", "Source chunk 3 about CO2RR.", "译文块3关于CO2RR。"),
        ("body_0004_ccc", "Source chunk 4 about acetate.", "译文块4关于乙酸盐。"),
    ]
    prev_out_sha = None
    prev_msg_id = None
    prev_cid = None

    for idx, (cid, src, zh) in enumerate(chunks):
        snap_path, pre_sha = save_pre_chunk_snapshot(tdir, cid, prefix)
        sem_sha = compute_semantic_context_sha256(prefix)
        out_sha = _sha(zh)
        msg_id = f"msg_{idx + 2}"
        job_id = f"cli_job_{idx + 2}"
        continued = idx > 0
        pre_chain_sha = chains[sid]["chain_sha256"] if continued else compute_session_chain_sha256([], mode="isolated_new_session")
        entries, chain_obj = _make_chain_step(entries, cid, out_sha, sid, msg_id)
        chains[sid] = chain_obj

        rec = {
            "chunk_id": cid,
            "input_sha256": _sha(src),
            "output_sha256": out_sha,
            "model_id": "iceman-contributor-free",
            "job_id": job_id,
            "session_id": sid,
            "requested_session_id": sid if continued else None,
            "session_continued": continued,
            "session_mismatch": False,
            "session_chain_mode": "continued_session" if continued else "isolated_new_session",
            "parent_session_id": sid if continued else None,
            "parent_message_id": prev_msg_id if continued else None,
            "parent_chunk_id": prev_cid if continued else None,
            "parent_chunk_output_sha256": prev_out_sha if continued else None,
            "session_chain_sha256": pre_chain_sha,
            "last_verified_message_id": msg_id,
            "request_fingerprint": _sha(f"fp_{cid}"),
            "input_contract_sha256": _sha(f"contract_{cid}"),
            "prompt_version": "academic-zh-chunk-v1",
            "context_mode": "context_continuous",
            "context_schema_version": CONTEXT_SCHEMA_VERSION,
            "pre_context_sha256": pre_sha,
            "semantic_context_sha256": sem_sha,
            "pre_context_snapshot": str(snap_path),
            "state": "complete",
        }
        records.append(rec)
        ctx = update_context_after_verified_chunk(
            tdir,
            ctx,
            asset_name="body",
            chunk_id=cid,
            source_chunk=src,
            translated_chunk=zh,
            session_id=sid,
            last_message_id=msg_id,
            model_id="iceman-contributor-free",
            job_id=job_id,
        )
        advance_prefix_context_in_memory(prefix, asset_name="body", chunk_id=cid, source_chunk=src, translated_chunk=zh)
        prev_out_sha = out_sha
        prev_msg_id = msg_id
        prev_cid = cid

    # Downstream chunk body_0006 fails on the same session, marking it contaminated
    ctx = mark_session_contaminated(
        tdir,
        ctx,
        session_id=sid,
        job_id="cli_job_6_fail",
        model_id="iceman-contributor-free",
        chunk_id="body_0006_ddd",
        reason="NUMERIC_MISMATCH",
    )
    return chunks, records, sid


def test_1_pre_contamination_verified_chunks_reused_and_session_blocked_for_new_calls(tmp_path: Path):
    """Test 1: Chunks verified before session contamination are reusable in a fresh instance; contaminated session stays blocked."""
    tdir = tmp_path / "translation"
    chunks, records, sid = _setup_run1_chain(tdir)

    # Fresh recovery instance: discard all in-memory state and reload from disk
    fresh_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    assert sid in (fresh_ctx.get("session_state") or {}).get("contaminated_sessions", [])
    assert (fresh_ctx.get("session_state") or {}).get("active_session_id") is None

    fresh_prefix = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")
    fresh_chains: dict[str, dict] = {}
    entries: list[dict] = []

    for idx, ((cid, src, zh), rec) in enumerate(zip(chunks, records)):
        ok, reason = verify_chunk_context_compatibility(
            translation_dir=tdir,
            chunk_id=cid,
            source_chunk=src,
            old_record=rec,
            live_context=fresh_ctx,
            prefix_ctx=fresh_prefix,
            active_session_chains=fresh_chains,
            upstream_retranslated_chunk_ids=set(),
            current_prompt_version="academic-zh-chunk-v1",
            authorized_model_ids={"iceman-contributor-free"},
            current_input_contract_sha256=_sha(f"contract_{cid}"),
        )
        assert ok is True, f"{cid} should be reusable, got {reason}"
        advance_prefix_context_in_memory(fresh_prefix, asset_name="body", chunk_id=cid, source_chunk=src, translated_chunk=zh)
        entries, chain_obj = _make_chain_step(entries, cid, rec["output_sha256"], sid, rec["last_verified_message_id"])
        fresh_chains[sid] = chain_obj


def test_2_post_contamination_or_unproven_chunks_rejected(tmp_path: Path):
    """Test 2: Chunks produced after contamination or lacking pre-contamination verified evidence are rejected."""
    tdir = tmp_path / "translation"
    chunks, records, sid = _setup_run1_chain(tdir)
    fresh_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    fresh_prefix = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")

    # Simulate a chunk verified AFTER contamination event in session_history
    late_cid = "body_0007_eee"
    snap_path, pre_sha = save_pre_chunk_snapshot(tdir, late_cid, fresh_prefix)
    sem_sha = compute_semantic_context_sha256(fresh_prefix)
    fresh_ctx = update_context_after_verified_chunk(
        tdir,
        fresh_ctx,
        asset_name="body",
        chunk_id=late_cid,
        source_chunk="Source 7",
        translated_chunk="译文7",
        session_id=sid,
        last_message_id="msg_late_7",
        model_id="iceman-contributor-free",
        job_id="cli_job_7_late",
    )
    entries, chain_obj = _make_chain_step([], records[0]["chunk_id"], records[0]["output_sha256"], sid, records[0]["last_verified_message_id"])
    entries, chain_obj = _make_chain_step(entries, late_cid, _sha("译文7"), sid, "msg_late_7")
    late_rec = dict(records[1])
    late_rec.update({
        "chunk_id": late_cid,
        "job_id": "cli_job_7_late",
        "last_verified_message_id": "msg_late_7",
        "pre_context_sha256": pre_sha,
        "semantic_context_sha256": sem_sha,
        "pre_context_snapshot": str(snap_path),
        "session_chain_sha256": chain_obj["chain_sha256"],
        "parent_message_id": records[0]["last_verified_message_id"],
        "parent_chunk_output_sha256": records[0]["output_sha256"],
    })

    ok, reason = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=late_cid,
        source_chunk="Source 7",
        old_record=late_rec,
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok is False and reason == "SESSION_CONTAMINATED"

    # Also verify missing session_history fails closed
    no_hist_ctx = json.loads(json.dumps(fresh_ctx))
    no_hist_ctx["session_state"]["session_history"] = []
    ok2, reason2 = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=records[1]["chunk_id"],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=no_hist_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok2 is False and reason2 == "SESSION_CONTAMINATED"

    # Also verify out-of-order/reversed list cannot spoof pre-contamination when event_seq proves late verification
    reordered_ctx = json.loads(json.dumps(fresh_ctx))
    hist = reordered_ctx["session_state"]["session_history"]
    late_entry = [h for h in hist if h.get("chunk_id") == late_cid][-1]
    assert isinstance(late_entry.get("event_seq"), int) and late_entry["event_seq"] > 0
    # Move late_entry to index 0 while retaining its later event_seq & timestamp -> MUST STILL REJECT
    reordered_ctx["session_state"]["session_history"] = [late_entry] + [h for h in hist if h.get("chunk_id") != late_cid]
    ok3, reason3 = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=late_cid,
        source_chunk="Source 7",
        old_record=late_rec,
        live_context=reordered_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok3 is False and reason3 == "SESSION_CONTAMINATED"

    # Also verify legacy entries lacking event_seq AND lacking valid timestamps fail closed (do not trust list order alone)
    legacy_no_ts_ctx = json.loads(json.dumps(fresh_ctx))
    for h in legacy_no_ts_ctx["session_state"]["session_history"]:
        h.pop("event_seq", None)
        h.pop("timestamp", None)
    _, chain0 = _make_chain_step([], records[0]["chunk_id"], records[0]["output_sha256"], sid, records[0]["last_verified_message_id"])
    ok4, reason4 = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=records[1]["chunk_id"],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=legacy_no_ts_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain0},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok4 is False and reason4 == "SESSION_CONTAMINATED"


def test_3_real_context_change_still_invalidates(tmp_path: Path):
    """Test 3: Real upstream context change (e.g. prev_chunk_tail changed) still rejects reuse."""
    tdir = tmp_path / "translation"
    chunks, records, sid = _setup_run1_chain(tdir)
    fresh_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    fresh_prefix = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")

    # Advance with a DIFFERENT translation for chunk 2 so prev_chunk_tail changes for chunk 3
    advance_prefix_context_in_memory(
        fresh_prefix,
        asset_name="body",
        chunk_id=chunks[0][0],
        source_chunk=chunks[0][1],
        translated_chunk="完全不同的上游译文尾部内容。",
    )
    _, chain_obj = _make_chain_step([], chunks[0][0], records[0]["output_sha256"], sid, records[0]["last_verified_message_id"])
    ok, reason = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[1][0],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids={chunks[0][0]},
    )
    assert ok is False and reason == "UPSTREAM_TAIL_CHANGED"


def test_4_upstream_retranslated_without_dependent_context_change_allows_reuse(tmp_path: Path):
    """Test 4: Marking an unrelated upstream chunk retranslated does not cascade when dependent context is unchanged."""
    tdir = tmp_path / "translation"
    chunks, records, sid = _setup_run1_chain(tdir)
    fresh_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    fresh_prefix = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")

    advance_prefix_context_in_memory(fresh_prefix, asset_name="body", chunk_id=chunks[0][0], source_chunk=chunks[0][1], translated_chunk=chunks[0][2])
    entries, chain_obj = _make_chain_step([], chunks[0][0], records[0]["output_sha256"], sid, records[0]["last_verified_message_id"])
    advance_prefix_context_in_memory(fresh_prefix, asset_name="body", chunk_id=chunks[1][0], source_chunk=chunks[1][1], translated_chunk=chunks[1][2])
    entries, chain_obj = _make_chain_step(entries, chunks[1][0], records[1]["output_sha256"], sid, records[1]["last_verified_message_id"])

    # Suppose body_0001_unrelated was retranslated, but body_0004's actual dependencies & prev_chunk_tail are unchanged
    ok, reason = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[2][0],
        source_chunk=chunks[2][1],
        old_record=records[2],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids={"body_0001_unrelated"},
    )
    assert ok is True and reason == "EXACT_PREFIX_MATCH"

    # Even when an unrelated rolling_summary line differs (so prefix_pre_sha != old_pre),
    # downstream with unchanged dependencies and unchanged prev_chunk_tail still returns COMPATIBLE_INDEPENDENT_DOWNSTREAM.
    fresh_prefix["rolling_summary"] = ["[body_0001_unrelated] new summary"] + list(fresh_prefix.get("rolling_summary") or [])
    ok2, reason2 = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[2][0],
        source_chunk=chunks[2][1],
        old_record=records[2],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids={"body_0001_unrelated"},
    )
    assert ok2 is True and reason2 == "COMPATIBLE_INDEPENDENT_DOWNSTREAM"


def test_5_security_gates_preserved_and_legacy_compatible(tmp_path: Path):
    """Test 5: Input contract, session chain, corrupt snapshot still reject; legacy record without request_fingerprint remains compatible."""
    tdir = tmp_path / "translation"
    chunks, records, sid = _setup_run1_chain(tdir)
    fresh_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    fresh_prefix = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")
    advance_prefix_context_in_memory(fresh_prefix, asset_name="body", chunk_id=chunks[0][0], source_chunk=chunks[0][1], translated_chunk=chunks[0][2])
    _, chain_obj = _make_chain_step([], chunks[0][0], records[0]["output_sha256"], sid, records[0]["last_verified_message_id"])

    # 5a. Input contract changed -> reject
    ok_ic, rsn_ic = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[1][0],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids=set(),
        current_input_contract_sha256=_sha("tampered_contract"),
    )
    assert ok_ic is False and rsn_ic == "INPUT_CONTRACT_CHANGED"

    # 5b. Session chain mismatch -> reject
    bad_chain = dict(chain_obj, chain_sha256=_sha("wrong_chain"))
    ok_sc, rsn_sc = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[1][0],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: bad_chain},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok_sc is False and rsn_sc == "SESSION_CHAIN_INVALIDATED"

    # 5c. Corrupt snapshot -> reject
    Path(records[1]["pre_context_snapshot"]).write_text("{corrupt", encoding="utf-8")
    ok_sn, rsn_sn = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[1][0],
        source_chunk=chunks[1][1],
        old_record=records[1],
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={sid: chain_obj},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok_sn is False and rsn_sn == "SNAPSHOT_CORRUPT"

    # 5d. Legacy record without request_fingerprint/session_chain_sha256 still compatible on chunk 0
    legacy_rec = dict(records[0])
    legacy_rec.pop("request_fingerprint", None)
    legacy_rec.pop("session_chain_sha256", None)
    legacy_rec.pop("input_contract_sha256", None)
    fresh_prefix0 = build_initial_prefix_context(fresh_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")
    ok_leg, _ = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=chunks[0][0],
        source_chunk=chunks[0][1],
        old_record=legacy_rec,
        live_context=fresh_ctx,
        prefix_ctx=fresh_prefix0,
        active_session_chains={},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok_leg is True


def test_6_fine_grained_subchunk_reuse_and_legacy_ts_compatibility(tmp_path: Path):
    """Test 6: Verified subchunks pass real validator for reuse, and legacy records without event_seq but valid timestamps remain compatible."""
    from scripts.translation_validator import validate_translation_chunk

    sub_dir = tmp_path / "diagnostics" / "body_0007_xxx" / "subchunks"
    sub_dir.mkdir(parents=True)
    sub2_zh = sub_dir / "body_0007_xxx__sub_02_d32bc391.zh.md"
    sub2_src = "The electrode achieved 32% ethylene FE at 100 mA cm-2 for 80 h."
    sub2_text = "该电极在 100 mA cm-2 条件下实现了 32% 的乙烯法拉第效率（FE），稳定运行 80 h。"
    sub2_zh.write_text(sub2_text, encoding="utf-8")
    prog_path = sub_dir.parent / "subchunks_progress.json"
    prog_path.write_text(json.dumps({
        "schema_version": 1,
        "parent_chunk_id": "body_0007_xxx",
        "subchunks": [{
            "sub_id": "body_0007_xxx__sub_02_d32bc391",
            "state": "complete",
            "model_id": "hy4-flash-free",
            "input_sha256": _sha(sub2_src),
            "output_path": str(sub2_zh),
            "output_sha256": _sha(sub2_text),
        }],
    }), encoding="utf-8")

    loaded = json.loads(prog_path.read_text(encoding="utf-8"))
    rec = loaded["subchunks"][0]
    assert rec["state"] == "complete"
    assert rec["input_sha256"] == _sha(sub2_src)
    disk_zh = Path(rec["output_path"]).read_text(encoding="utf-8")
    assert _sha(disk_zh) == rec["output_sha256"]
    val_res = validate_translation_chunk(sub2_src, disk_zh)
    assert val_res.is_valid is True

    # Legacy format without event_seq but with valid monotonic ISO timestamps remains compatible
    tdir = tmp_path / "legacy_translation"
    chunks, records, sid = _setup_run1_chain(tdir)
    legacy_ctx = init_or_load_translation_context(tdir, bundle={"title": "Test Paper", "doi": "10.1000/test"}, source_text="full_source")
    assert all(isinstance(h.get("event_seq"), int) for h in legacy_ctx["session_state"]["session_history"])
    for h in legacy_ctx["session_state"]["session_history"]:
        h.pop("event_seq", None)
    legacy_ctx["session_state"].pop("event_seq", None)
    fresh_prefix = build_initial_prefix_context(legacy_ctx, Path(records[0]["pre_context_snapshot"]), asset_name="body")
    ok_leg, rsn_leg = verify_chunk_context_compatibility(
        translation_dir=tdir,
        chunk_id=records[0]["chunk_id"],
        source_chunk=chunks[0][1],
        old_record=records[0],
        live_context=legacy_ctx,
        prefix_ctx=fresh_prefix,
        active_session_chains={},
        upstream_retranslated_chunk_ids=set(),
    )
    assert ok_leg is True and rsn_leg == "EXACT_PREFIX_MATCH"
