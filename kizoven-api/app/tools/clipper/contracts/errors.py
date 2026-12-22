"""Structured human-readable error classification while preserving raw technical messages."""

from __future__ import annotations

from typing import Any


_ERROR_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("insufficient_credits",),
        "insufficient_credits",
        "Kredit tidak cukup untuk melanjutkan proses.",
    ),
    (
        ("audio_only_not_supported", "does not contain any video stream", "audio-only"),
        "AUDIO_ONLY_NOT_SUPPORTED",
        "File audio murni belum didukung. Silakan unggah file video (.mp4, .mov, atau .webm).",
    ),
    (
        ("livestream", "is_live"),
        "LIVESTREAM_UNSUPPORTED",
        "Siaran langsung (livestream) yang masih berlangsung belum didukung. Tunggu hingga siaran selesai.",
    ),
    (
        ("outside allowed", "outside the allowed", "3-hour"),
        "DURATION_OUT_OF_BOUNDS",
        "Durasi video berada di luar batas yang diizinkan (minimal 10 detik, maksimal 3 jam).",
    ),
    (
        ("ssrf", "unsupported url scheme", "dns resolution failed", "valid hostname", "external url must not be empty"),
        "UNSAFE_URL",
        "Tautan video tidak valid atau tidak dapat diakses dari internet publik.",
    ),
    (
        ("sign in to confirm you're not a bot", "confirm you're not a bot", "http error 403", "403: forbidden"),
        "BOT_BLOCKED",
        "Platform sumber membatasi akses otomatis untuk video ini. Coba unggah file videonya langsung.",
    ),
    (
        ("private video", "video unavailable", "members-only", "sign in to confirm your age", "this video is unavailable"),
        "VIDEO_UNAVAILABLE",
        "Video bersifat privat, dibatasi umur, atau sudah tidak tersedia di platform sumber.",
    ),
    (
        ("deepgram_api_key", "gemini_api_key", "e2b_api_key", "requires non-empty configuration"),
        "MISSING_API_KEY",
        "Konfigurasi layanan AI di server belum lengkap. Hubungi pengelola sistem.",
    ),
    (
        ("503", "429", "rate limit", "resource_exhausted", "temporarily unavailable"),
        "PROVIDER_BUSY",
        "Layanan AI sedang sibuk sementara. Silakan coba lagi beberapa saat.",
    ),
    (
        ("was cancelled", "cancelled by user", "canceled"),
        "CANCELLED",
        "Proses dibatalkan oleh pengguna.",
    ),
    (
        ("ffmpeg", "ffprobe", "render failed"),
        "RENDER_FAILED",
        "Gagal memproses atau merender segmen video. Coba ulangi atau ubah mode framing.",
    ),
)


def _normalize_text(raw_message: str | None) -> str:
    return (
        str(raw_message or "")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .strip()
        .lower()
    )


def classify_error(raw_message: str | None) -> tuple[str, str]:
    """Map a raw technical error string to `(error_code, user_message)`."""
    low = _normalize_text(raw_message)
    if not low:
        return (
            "INTERNAL_ERROR",
            "Terjadi kendala saat memproses video. Silakan coba lagi.",
        )
    for needles, code, msg in _ERROR_RULES:
        if any(needle in low for needle in needles):
            return code, msg
    return (
        "INTERNAL_ERROR",
        "Terjadi kendala saat memproses video. Silakan coba lagi.",
    )


def classify_probe_error(raw_message: str | None) -> tuple[str, str]:
    """Classify a `/api/probe` failure into `(error_code, user_message)` without leaking infra details."""
    low = _normalize_text(raw_message)

    if any(n in low for n in ("timed out", "timeout", "timeoutexpired")):
        return (
            "probe_timeout",
            "Pemeriksaan video terlalu lama dan dihentikan otomatis. Coba lagi, atau langsung klik Tetap buat klip.",
        )

    if any(
        n in low
        for n in (
            "not a bot",
            "confirm you're not a bot",
            "cookies-from-browser",
            "http error 403",
            "403: forbidden",
            "http error 429",
            "too many requests",
            "rate limit",
            "requested format is not available",
        )
    ):
        return (
            "source_blocked",
            "Video ini belum bisa diperiksa sekarang karena dibatasi oleh platform sumber. Coba lagi, atau langsung klik Tetap buat klip.",
        )

    if any(n in low for n in ("livestream", "is_live")):
        return (
            "unsupported_source",
            "Siaran langsung (livestream) yang masih berlangsung belum didukung. Tunggu hingga siaran selesai, atau pilih video lain.",
        )

    if any(n in low for n in ("outside the allowed", "outside allowed", "3-hour")):
        return (
            "unsupported_source",
            "Durasi video berada di luar batas yang diizinkan (minimal 10 detik, maksimal 3 jam).",
        )

    if any(
        n in low
        for n in (
            "unsupported url",
            "not supported",
            "audio_only",
            "no extractor",
        )
    ):
        return (
            "unsupported_source",
            "Tautan atau format video ini belum didukung. Gunakan tautan video publik lain atau unggah file video langsung.",
        )

    if any(
        n in low
        for n in (
            "private video",
            "video unavailable",
            "this video is unavailable",
            "members-only",
            "confirm your age",
            "age-restricted",
            "http error 404",
            "not found",
            "removed",
            "deleted",
            "copyright",
            "geo-restricted",
            "not available in your country",
        )
    ):
        return (
            "source_unavailable",
            "Video tidak tersedia, bersifat privat, dibatasi umur, atau sudah dihapus di platform sumber.",
        )

    return (
        "source_unavailable",
        "Video ini belum bisa diperiksa sekarang. Coba lagi, atau langsung klik Tetap buat klip.",
    )


def enrich_error_fields(payload: dict[str, Any], raw_message: str | None) -> None:
    """Attach `error_code` and `user_message` onto a dict without altering raw `error_message`."""
    if not raw_message:
        return
    code, user_msg = classify_error(raw_message)
    payload["error_code"] = code
    payload["user_message"] = user_msg
