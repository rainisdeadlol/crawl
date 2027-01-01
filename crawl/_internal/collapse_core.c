/* collapse_core.c - C rewrite of _collapse_repeated_regions' hot path.
 *
 * Scope: pure-ASCII input only (caller falls back to the Python path
 * otherwise, where Python-re's Unicode \w and casefold apply). Replicates:
 *   _SHAPE_SENTENCE_SPLIT = ((?<=[.!?])\s+(?=[A-Z0-9"'])|\n+)
 *   _CHROME_TOKENS        = \w+   (ASCII: [A-Za-z0-9_])
 *   key = " ".join(sentence.split()).casefold()
 * plus unit merging, the key index, run matching, and the keep decisions.
 * The caller rebuilds the text from the returned boundaries and keep map.
 *
 * Build: clang -O3 -shared -fPIC -o collapse_core.so collapse_core.c
 *   (ASCII path only; link -lutf8proc for the UTF-8 path below.)
 *
 * UTF-8 path: when the input is not ASCII, the same pipeline runs over
 * codepoints using utf8proc - UTF8PROC_CASEFOLD replicates Python's
 * str.casefold() (both are Unicode CaseFolding.txt), and the \w/\s
 * classes use utf8proc categories to mirror Python-re's Unicode-aware
 * classes on this engine's patterns. The Python side differential-fuzzes
 * multilingual inputs against the Python original before enabling it.
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <utf8proc.h>

static int is_ws(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}
static int is_word(unsigned char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
           (c >= '0' && c <= '9') || c == '_';
}

/* Unicode-aware classifiers for the UTF-8 path, mirroring Python-re:
 * \s = ASCII ws + categories ZS/ZL/ZP (+0x85, 0x1c-1f);
 * \w = ASCII [A-Za-z0-9_] + isalnum() semantics (L*, ND, NL, NO). */
static int cp_ws(utf8proc_int32_t cp) {
    if (cp == ' ' || cp == '\t' || cp == '\n' || cp == '\r' ||
        cp == '\f' || cp == '\v') return 1;
    if (cp >= 0x1c && cp <= 0x1f) return 1;
    if (cp == 0x85) return 1;
    utf8proc_category_t cat = utf8proc_category(cp);
    return cat == UTF8PROC_CATEGORY_ZS || cat == UTF8PROC_CATEGORY_ZL ||
           cat == UTF8PROC_CATEGORY_ZP;
}
static int cp_word(utf8proc_int32_t cp) {
    if ((cp >= 'a' && cp <= 'z') || (cp >= 'A' && cp <= 'Z') ||
        (cp >= '0' && cp <= '9') || cp == '_') return 1;
    utf8proc_category_t cat = utf8proc_category(cp);
    return (cat >= UTF8PROC_CATEGORY_LU && cat <= UTF8PROC_CATEGORY_LO) ||
           cat == UTF8PROC_CATEGORY_ND || cat == UTF8PROC_CATEGORY_NL ||
           cat == UTF8PROC_CATEGORY_NO;
}

/* Decode the codepoint at text[*p] (UTF-8), advancing *p. Invalid bytes
 * decode as themselves (Latin-1 style), matching Python's permissive
 * handlers on the inputs we see; the fuzz suite guards the fidelity. */
static utf8proc_int32_t cp_at(const unsigned char* text, int64_t n, int64_t* p) {
    utf8proc_int32_t cp = -1;
    utf8proc_int32_t w = utf8proc_iterate(text + *p, (utf8proc_ssize_t)(n - *p), &cp);
    if (w < 1) { cp = text[*p]; *p += 1; return cp; }
    *p += w;
    return cp;
}

/* Casefold one sentence via utf8proc (Python str.casefold() parity).
 * Returns a malloc'd buffer, *out_len set. */
static unsigned char* fold_sentence(const unsigned char* text, int64_t a,
                                    int64_t b, int64_t* out_len) {
    utf8proc_uint8_t* folded = NULL;
    utf8proc_ssize_t flen = utf8proc_map(text + a, (utf8proc_ssize_t)(b - a),
                                         &folded, UTF8PROC_CASEFOLD);
    if (flen < 0) {
        size_t len = (size_t)(b - a);
        folded = malloc(len + 1);
        memcpy(folded, text + a, len);
        folded[len] = 0;
        *out_len = len;
        return folded;
    }
    *out_len = flen;
    return folded;
}

static int is_ws_u(const unsigned char* s, int64_t n, int64_t* p) {
    int64_t q = *p;
    utf8proc_int32_t cp = cp_at(s, n, &q);
    if (!cp_ws(cp)) return 0;
    *p = q;
    return 1;
}
static int is_word_u(const unsigned char* s, int64_t n, int64_t* p) {
    int64_t q = *p;
    utf8proc_int32_t cp = cp_at(s, n, &q);
    if (!cp_word(cp)) return 0;
    *p = q;
    return 1;
}
static int in_class(unsigned char c) {  /* [A-Z0-9"'] */
    return (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '"' || c == '\'';
}

/* FNV-1a over the normalized key bytes */
static uint64_t hash_key(const unsigned char* k, size_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) { h ^= k[i]; h *= 1099511628211ULL; }
    return h;
}

typedef struct { int32_t start, end, sep_start, sep_end; } piece_t;

/* Open-addressing map: normalized key -> list of unit positions. */
typedef struct { int64_t h; int32_t* poss; int n, cap; } slot_t;

int collapse_run(const unsigned char* text, int64_t n, int unicode,
                 int min_sent_words, int min_run_units, int min_run_tokens,
                 int min_removed_tokens,
                 int32_t** out_pieces, int32_t* out_n_pieces,
                 int32_t** out_unit_first, int32_t** out_unit_last,
                 uint8_t** out_keep, int32_t* out_n_units,
                 int64_t* out_removed) {
    /* pass 1: sentence/separator boundaries, replicating the alternation */
    int cap_pieces = 64;
    piece_t* pieces = malloc(cap_pieces * sizeof(piece_t));
    int np = 0;
    int64_t sent_start = 0, i = 0;
    while (i < n) {
        int split_here = 0;
        int64_t sep_s = -1, sep_e = -1;
        int64_t ws_w = 0;
        if (unicode) {
            int64_t save = i;
            ws_w = 0;
            if (i > 0 && (text[i - 1] == '.' || text[i - 1] == '!' ||
                          text[i - 1] == '?')) {
                int64_t j = i;
                while (j < n) {
                    int64_t save2 = j;
                    if (!is_ws_u(text, n, &j)) { j = save2; break; }
                }
                ws_w = j - i;
            }
            if (ws_w <= 0) {
                /* not a ws position: advance one codepoint below */
            }
        }
        if (!unicode && i > 0 && is_ws(text[i]) &&
            (text[i - 1] == '.' || text[i - 1] == '!' || text[i - 1] == '?')) {
            ws_w = 0;
            int64_t j = i;
            while (j < n && is_ws(text[j])) j++;
            ws_w = j - i;
        }
        if (ws_w > 0) {
            /* alt 1: (?<=[.!?])\s+(?=[A-Z0-9"']) - greedy run, then the
             * lookahead must hold at the run's end (re backtracks only
             * over \s chars, all of which fail the class, so effectively
             * the full run must be followed by a class char) */
            int64_t j = i + ws_w;
            if (j < n && in_class(text[j])) {
                sep_s = i; sep_e = j; split_here = 1;
            }
        }
        if (!split_here && text[i] == '\n') {  /* alt 2: \n+ */
            int64_t j = i;
            while (j < n && text[j] == '\n') j++;
            sep_s = i; sep_e = j; split_here = 1;
        }
        if (split_here) {
            if (np + 2 > cap_pieces) {
                cap_pieces *= 2;
                pieces = realloc(pieces, cap_pieces * sizeof(piece_t));
            }
            pieces[np++] = (piece_t){(int32_t)sent_start, (int32_t)i,
                                     (int32_t)sep_s, (int32_t)sep_e};
            i = sep_e;
            sent_start = i;
        } else if (unicode) {
            /* advance one codepoint, not one byte */
            cp_at(text, n, &i);
        } else {
            i++;
        }
    }
    if (np + 1 > cap_pieces) pieces = realloc(pieces, cap_pieces * sizeof(piece_t));
    pieces[np++] = (piece_t){(int32_t)sent_start, (int32_t)n, -1, -1};
    int n_sent = np;

    /* pass 2: per-sentence normalized key + token count; unit building.
     * kbuf holds every key; each merged sentence's key is copied a second
     * time, and casefold expansion can grow a codepoint up to 3x - so
     * direct writes + copies reach 6n + n_sent on the unicode path, and
     * the allocation carries headroom beyond that. (The first build used
     * n + n_sent and overflowed on the large fixture - ASAN named the
     * memmove.) */
    unsigned char* kbuf = malloc((size_t)(unicode ? 8 : 2) * n +
                                 (size_t)n_sent + 64);
    int32_t* unit_first = malloc(n_sent * sizeof(int32_t));
    int32_t* unit_last = malloc(n_sent * sizeof(int32_t));
    int64_t* unit_toktotal = malloc(n_sent * sizeof(int64_t));
    /* per-unit key spans into kbuf */
    int64_t* key_off = malloc(n_sent * sizeof(int64_t));
    int64_t* key_len = malloc(n_sent * sizeof(int64_t));
    int n_units = 0;
    int64_t kw = 0;
    for (int s = 0; s < n_sent; s++) {
        int64_t a = pieces[s].start, b = pieces[s].end;
        /* key: casefold (utf8 path) or ASCII-lower, internal whitespace
         * runs collapsed to ' ' */
        int64_t kstart = kw;
        int in_ws = 0;
        int n_words = 0;
        const unsigned char* kb;
        int64_t kb_len;
        unsigned char* folded = NULL;
        if (unicode) {
            folded = fold_sentence(text, a, b, &kb_len);
            kb = folded;
        } else {
            kb = text + a;
            kb_len = b - a;
        }
        for (int64_t p = 0; p < kb_len;) {
            if (unicode) {
                int64_t save = p;
                if (is_ws_u(kb, kb_len, &p)) {
                    if (!in_ws && kw > kstart) { kbuf[kw++] = ' '; in_ws = 1; }
                } else {
                    cp_at(kb, kb_len, &p);  /* advance past the codepoint */
                    in_ws = 0;
                    for (int64_t q = save; q < p; q++) kbuf[kw++] = kb[q];
                }
            } else {
                unsigned char c = kb[p];
                if (is_ws(c)) {
                    if (!in_ws && kw > kstart) { kbuf[kw++] = ' '; in_ws = 1; }
                } else {
                    in_ws = 0;
                    kbuf[kw++] = (unsigned char)((c >= 'A' && c <= 'Z') ? c + 32 : c);
                }
                p++;
            }
        }
        /* count words the way key.split() does (non-empty ws-separated) */
        n_words = 0;
        in_ws = 1;
        for (int64_t p = kstart; p < kw; p++) {
            if (kbuf[p] == ' ') in_ws = 1;
            else if (in_ws) { n_words++; in_ws = 0; }
        }
        if (kw > kstart && kbuf[kw - 1] == ' ') kw--;  /* no trailing space */
        int64_t klen = kw - kstart;
        /* tokens: \w+ runs over the casefolded sentence */
        int64_t toks = 0;
        int64_t p = 0;
        while (p < kb_len) {
            if (unicode) {
                if (is_word_u(kb, kb_len, &p)) {
                    toks++;
                    while (p < kb_len && is_word_u(kb, kb_len, &p)) {}
                } else {
                    cp_at(kb, kb_len, &p);
                }
            } else {
                if (is_word(kb[p])) {
                    toks++;
                    while (p < kb_len && is_word(kb[p])) p++;
                } else p++;
            }
        }
        free(folded);
        int new_unit = (n_words >= min_sent_words) || (n_units == 0);
        if (new_unit) {
            unit_first[n_units] = s; unit_last[n_units] = s;
            key_off[n_units] = kstart; key_len[n_units] = klen;
            unit_toktotal[n_units] = toks;
            n_units++;
        } else {
            int u = n_units - 1;
            unit_last[u] = s;
            unit_toktotal[u] += toks;
            /* key = old key + ' ' + this key */
            kbuf[kw++] = ' ';
            memmove(kbuf + kw, kbuf + kstart, (size_t)klen);
            kw += klen;
            key_len[u] = kw - key_off[u];
        }
    }

    /* pass 3: key index + run matching + keep decisions */
    int32_t* keep = malloc(n_units * sizeof(int32_t));
    for (int u = 0; u < n_units; u++) keep[u] = 1;
    int hcap = 1; while (hcap < n_units * 2) hcap <<= 1;
    slot_t* slots = calloc(hcap, sizeof(slot_t));
#define SLOT(kbytes, klen_) (&slots[(hash_key(kbytes, klen_) & (uint64_t)(hcap - 1))])
    for (int u = 0; u < n_units; u++) {
        slot_t* s = SLOT(kbuf + key_off[u], key_len[u]);
        while (s->poss && s->h != hash_key(kbuf + key_off[u], key_len[u]))
            s = &slots[((s - slots) + 1) & (hcap - 1)];
        if (!s->poss) {
            s->h = hash_key(kbuf + key_off[u], key_len[u]);
            s->cap = 4; s->n = 0;
            s->poss = malloc(4 * sizeof(int32_t));
        } else if (s->n == s->cap) {
            s->cap *= 2; s->poss = realloc(s->poss, s->cap * sizeof(int32_t));
        }
        s->poss[s->n++] = u;
    }
    int64_t removed = 0;
    int u = 0;
    while (u < n_units) {
        int best = 0;
        slot_t* s = SLOT(kbuf + key_off[u], key_len[u]);
        uint64_t h = hash_key(kbuf + key_off[u], key_len[u]);
        while (s->poss && s->h != h) s = &slots[((s - slots) + 1) & (hcap - 1)];
        if (s->poss) {
            for (int q = 0; q < s->n; q++) {
                int j = s->poss[q];
                if (j >= u || !keep[j]) continue;
                int len = 0;
                while (u + len < n_units && j + len < u &&
                       key_len[u + len] == key_len[j + len] &&
                       memcmp(kbuf + key_off[u + len], kbuf + key_off[j + len],
                              (size_t)key_len[u + len]) == 0)
                    len++;
                if (len > best) best = len;
            }
        }
        if (best >= min_run_units) {
            int64_t run_tokens = 0;
            for (int t = 0; t < best; t++) run_tokens += unit_toktotal[u + t];
            if (run_tokens >= min_run_tokens) {
                for (int t = 0; t < best; t++) {
                    removed += unit_toktotal[u + t];
                    keep[u + t] = 0;
                }
                u += best;
                continue;
            }
        }
        u++;
    }
    if (removed < min_removed_tokens) {
        for (int v = 0; v < n_units; v++) keep[v] = 1;
    }

    *out_pieces = (int32_t*)pieces;
    *out_n_pieces = np;
    *out_unit_first = unit_first;
    *out_unit_last = unit_last;
    *out_keep = (uint8_t*)malloc(n_units);
    for (int v = 0; v < n_units; v++) (*out_keep)[v] = (uint8_t)keep[v];
    *out_n_units = n_units;
    *out_removed = removed;
    free(kbuf); free(unit_toktotal); free(key_off); free(key_len);
    free(keep); free(slots);
    return 0;
}

/* Exported shims: the ASCII fast path (no utf8proc calls) and the
 * UTF-8 path (utf8proc casefold + category classes). */
int collapse_ascii(const unsigned char* text, int64_t n,
                   int min_sent_words, int min_run_units, int min_run_tokens,
                   int min_removed_tokens,
                   int32_t** out_pieces, int32_t* out_n_pieces,
                   int32_t** out_unit_first, int32_t** out_unit_last,
                   uint8_t** out_keep, int32_t* out_n_units,
                   int64_t* out_removed) {
    return collapse_run(text, n, 0, min_sent_words, min_run_units,
                        min_run_tokens, min_removed_tokens, out_pieces,
                        out_n_pieces, out_unit_first, out_unit_last,
                        out_keep, out_n_units, out_removed);
}

int collapse_utf8(const unsigned char* text, int64_t n,
                  int min_sent_words, int min_run_units, int min_run_tokens,
                  int min_removed_tokens,
                  int32_t** out_pieces, int32_t* out_n_pieces,
                  int32_t** out_unit_first, int32_t** out_unit_last,
                  uint8_t** out_keep, int32_t* out_n_units,
                  int64_t* out_removed) {
    return collapse_run(text, n, 1, min_sent_words, min_run_units,
                        min_run_tokens, min_removed_tokens, out_pieces,
                        out_n_pieces, out_unit_first, out_unit_last,
                        out_keep, out_n_units, out_removed);
}
