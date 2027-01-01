/* content_region_c.c - C rewrite of detect_main_region's summary walk.
 *
 * Reads the libxml2 tree directly through the node pointer behind lxml
 * elements (offset 24 in this lxml build's element object; the caller
 * validates node->name against the element tag). Replicates:
 *   - the bottom-up four-scalar word summary (count, empty, starts-ws,
 *     ends-ws) with the O(1) boundary-fusion join,
 *   - heading/link counts (h1..h6 / a),
 *   - per-element scores: words + 4*heads - 6*links.
 * Comment/PI nodes contribute zero (their content is skipped; the text
 * nodes around them fold), matching the Python pass's iter semantics.
 *
 * Whitespace is Unicode-aware via utf8proc (ZS/ZL/ZP + controls),
 * matching Python str.split(). The selection loop (chrome skip,
 * excluded tags, first-max) stays in Python over the returned arrays.
 *
 * Build: clang -O3 -shared -fPIC -o content_region_c.so content_region_c.c -lutf8proc
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <utf8proc.h>

typedef struct xnode {
    void* _private;
    int type;
    const unsigned char* name;
    struct xnode* children;
    struct xnode* last;
    struct xnode* parent;
    struct xnode* next;
    struct xnode* prev;
    struct xnode* doc;
    void* ns;
    const unsigned char* content;
    struct xattr* properties;
} xnode_t;

enum { XML_ELEMENT_NODE = 1, XML_TEXT_NODE = 3, XML_COMMENT_NODE = 8 };

typedef struct xattr {
    void* _private;
    int type;
    const unsigned char* name;
    struct xnode* children;
    struct xnode* last;
    struct xattr* next;
} xattr_t;

/* byte-level classes for the ASCII range; bytes >= 0x80 decode through
 * utf8proc (the collapse accelerator's pattern: tables for the common
 * case, decode only for non-ASCII) */
static const unsigned char WS_TABLE[256] = {
    [' '] = 1, ['\t'] = 1, ['\n'] = 1, ['\r'] = 1,
    ['\f'] = 1, ['\v'] = 1,
    [0x1c] = 1, [0x1d] = 1, [0x1e] = 1, [0x1f] = 1,
};
static const unsigned char WORD_TABLE[256] = {
    ['a'] = 1, ['b'] = 1, ['c'] = 1, ['d'] = 1, ['e'] = 1, ['f'] = 1,
    ['g'] = 1, ['h'] = 1, ['i'] = 1, ['j'] = 1, ['k'] = 1, ['l'] = 1,
    ['m'] = 1, ['n'] = 1, ['o'] = 1, ['p'] = 1, ['q'] = 1, ['r'] = 1,
    ['s'] = 1, ['t'] = 1, ['u'] = 1, ['v'] = 1, ['w'] = 1, ['x'] = 1,
    ['y'] = 1, ['z'] = 1,
    ['A'] = 1, ['B'] = 1, ['C'] = 1, ['D'] = 1, ['E'] = 1, ['F'] = 1,
    ['G'] = 1, ['H'] = 1, ['I'] = 1, ['J'] = 1, ['K'] = 1, ['L'] = 1,
    ['M'] = 1, ['N'] = 1, ['O'] = 1, ['P'] = 1, ['Q'] = 1, ['R'] = 1,
    ['S'] = 1, ['T'] = 1, ['U'] = 1, ['V'] = 1, ['W'] = 1, ['X'] = 1,
    ['Y'] = 1, ['Z'] = 1,
    ['0'] = 1, ['1'] = 1, ['2'] = 1, ['3'] = 1, ['4'] = 1, ['5'] = 1,
    ['6'] = 1, ['7'] = 1, ['8'] = 1, ['9'] = 1, ['_'] = 1,
};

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

typedef struct { int64_t n; int empty, starts_ws, ends_ws; } sum_t;

/* width of the whitespace codepoint at p (0 = not ws); ASCII bytes use
 * the table, non-ASCII decodes through utf8proc */
static int64_t ws_width(const unsigned char* s, int64_t len, int64_t p) {
    if (s[p] < 0x80) return WS_TABLE[s[p]] ? 1 : 0;
    utf8proc_int32_t cp = -1;
    utf8proc_ssize_t w = utf8proc_iterate(s + p, (utf8proc_ssize_t)(len - p), &cp);
    if (w < 1) return 0;
    return cp_ws(cp) ? w : 0;
}

static int64_t word_width(const unsigned char* s, int64_t len, int64_t p) {
    if (s[p] < 0x80) return WORD_TABLE[s[p]] ? 1 : 0;
    utf8proc_int32_t cp = -1;
    utf8proc_ssize_t w = utf8proc_iterate(s + p, (utf8proc_ssize_t)(len - p), &cp);
    if (w < 1) return 0;
    return cp_word(cp) ? w : 0;
}

static sum_t summarize(const unsigned char* s, int64_t len) {
    sum_t r = {0, 1, 1, 1};
    if (!s || len == 0) return r;
    int64_t i = 0;
    while (i < len) {
        int64_t w = ws_width(s, len, i);
        if (!w) break;
        i += w;
    }
    r.starts_ws = (i > 0);
    if (i >= len) return r;  /* all whitespace: empty summary */
    r.empty = 0;
    int in_word = 0;
    for (int64_t p = i; p < len;) {
        int64_t w = ws_width(s, len, p);
        if (w) { in_word = 0; p += w; continue; }
        w = word_width(s, len, p);
        if (w) { if (!in_word) r.n++; in_word = 1; p += w; continue; }
        in_word = 0;
        /* a non-ws, non-word codepoint: advance one codepoint */
        utf8proc_int32_t cp = -1;
        utf8proc_ssize_t uw = utf8proc_iterate(s + p, (utf8proc_ssize_t)(len - p), &cp);
        p += uw >= 1 ? uw : 1;
    }
    /* ends_ws: the final codepoint is whitespace */
    int64_t q = len - 1;
    while (q > 0 && (s[q] & 0xC0) == 0x80) q--;
    r.ends_ws = ws_width(s, len, q) ? 1 : 0;
    return r;
}

static sum_t join_sum(const sum_t* a, const sum_t* b) {
    if (a->empty) return *b;
    if (b->empty) return *a;
    sum_t r;
    r.n = a->n + b->n - ((a->ends_ws || b->starts_ws) ? 0 : 1);
    r.empty = 0;
    r.starts_ws = a->starts_ws;
    r.ends_ws = b->ends_ws;
    return r;
}

static int tag_is(const xnode_t* nd, const char* name) {
    return nd->name && strcmp((const char*)nd->name, name) == 0;
}

/* _EXCLUDED_TAGS from the Python module, mirrored for the C selection */
static const char* EXCLUDED[] = {
    "script", "style", "noscript", "svg", "template",
    "head", "meta", "link", "base", "title",
};

typedef struct { sum_t sum; int64_t heads; int64_t links; int64_t score; } info_t;

/* ptr -> doc-order index, open addressing */
typedef struct { const xnode_t* key; int64_t idx; } slot_t;
static slot_t* g_slots = NULL;
static int64_t g_mask = 0;
static info_t* g_infos = NULL;
static int g_overflow = 0;

static int64_t map_idx(const xnode_t* k) {
    uint64_t h = ((uint64_t)(uintptr_t)k >> 4) * 0x9E3779B97F4A7C15ULL;
    int64_t i = (int64_t)(h & (uint64_t)g_mask);
    while (g_slots[i].key) {
        if (g_slots[i].key == k) return g_slots[i].idx;
        i = (i + 1) & g_mask;
    }
    return -1;
}

static void map_put(const xnode_t* k, int64_t idx) {
    uint64_t h = ((uint64_t)(uintptr_t)k >> 4) * 0x9E3779B97F4A7C15ULL;
    int64_t i = (int64_t)(h & (uint64_t)g_mask);
    while (g_slots[i].key) i = (i + 1) & g_mask;
    g_slots[i].key = k;
    g_slots[i].idx = idx;
}

static int64_t g_next_idx = 0;

static void walk(xnode_t* el, int64_t depth) {
    if (depth > 50000) { g_overflow = 1; return; }
    /* pre-order = document order: the index assignment and the info fill
     * happen in this one walk */
    int64_t my = g_next_idx++;
    map_put(el, my);
    sum_t cur = {0, 1, 1, 1};
    int64_t heads = 0, links = 0;
    /* el.text: the first child, when it is a text node */
    if (el->children && el->children->type == XML_TEXT_NODE) {
        const unsigned char* c = el->children->content;
        cur = summarize(c, c ? (int64_t)strlen((const char*)c) : 0);
    }
    for (xnode_t* ch = el->children; ch; ch = ch->next) {
        if (ch->type == XML_COMMENT_NODE) continue;
        if (ch->type != XML_ELEMENT_NODE) {
            if (ch->type == XML_TEXT_NODE) {
                const unsigned char* c = ch->content;
                sum_t t = summarize(c, c ? (int64_t)strlen((const char*)c) : 0);
                cur = join_sum(&cur, &t);
            }
            continue;
        }
        walk(ch, depth + 1);
        info_t* ci = &g_infos[map_idx(ch)];
        cur = join_sum(&cur, &ci->sum);
        heads += ci->heads + (tag_is(ch, "h1") || tag_is(ch, "h2") ||
                              tag_is(ch, "h3") || tag_is(ch, "h4") ||
                              tag_is(ch, "h5") || tag_is(ch, "h6"));
        links += ci->links + tag_is(ch, "a");
    }
    g_infos[my].sum = cur;
    g_infos[my].heads = heads;
    g_infos[my].links = links;
    g_infos[my].score = cur.n + heads * 4 - links * 6;
}

int region_select(const void* root_cnode,
                  const char* const* patterns, int64_t n_patterns,
                  const void* winner_out, int* nonascii_out,
                  int32_t* path_out, int* path_len_out) {
    /* the full selection: walk + chrome skip + excluded tags + first-max.
     * Returns 0; winner_out = the winning element's C node pointer (or
     * the root's when nothing beats it); nonascii_out = 1 when any
     * class/id attribute contained non-ASCII bytes (the caller then
     * re-runs the Python path for exact Unicode lowering). */
    xnode_t* root = (xnode_t*)root_cnode;
    /* count elements for sizing */
    int64_t count = 0;
    xnode_t** stack = malloc((size_t)(4096) * sizeof(xnode_t*));
    int64_t stack_cap = 4096;
    if (!stack) return 2;
    int64_t sp = 0;
    stack[sp++] = root;
    while (sp > 0) {
        xnode_t* nd = stack[--sp];
        count++;
        for (xnode_t* c = nd->children; c; c = c->next)
            if (c->type == XML_ELEMENT_NODE) {
                if (sp >= stack_cap) {
                    stack_cap *= 2;
                    stack = realloc(stack, (size_t)stack_cap * sizeof(xnode_t*));
                }
                stack[sp++] = c;
            }
    }
    g_mask = 1024;
    while (g_mask < count * 2) g_mask <<= 1;
    g_mask -= 1;
    g_slots = calloc((size_t)g_mask + 1, sizeof(slot_t));
    g_infos = calloc((size_t)count + 1, sizeof(info_t));
    if (!g_slots || !g_infos) {
        free(stack); free(g_slots); free(g_infos);
        g_slots = NULL; g_infos = NULL;
        return 2;
    }
    g_overflow = 0;
    g_next_idx = 0;
    walk(root, 0);
    /* selection: doc order (pre-order), first max with score > 0,
     * chrome elements skipped, excluded tags score 0 */
    xnode_t* best = root;
    int64_t best_key = -1;
    int nonascii = 0;
    sp = 0;
    stack[sp++] = root;
    char lowbuf[4096];
    while (sp > 0) {
        xnode_t* nd = stack[--sp];
        int64_t i = map_idx(nd);
        if (i >= 0) {
            /* _is_chrome: lower(class + ' ' + id), then the pattern scan */
            const unsigned char* cls = NULL;
            const unsigned char* iid = NULL;
            int has_high = 0;
            for (xattr_t* a = nd->properties; a; a = a->next) {
                if (a->name && strcmp((const char*)a->name, "class") == 0)
                    cls = a->children ? a->children->content : NULL;
                else if (a->name && strcmp((const char*)a->name, "id") == 0)
                    iid = a->children ? a->children->content : NULL;
            }
            int64_t low_len = 0;
            int skip = 0;
            for (int pass_i = 0; pass_i < 2 && !skip; pass_i++) {
                const unsigned char* src = pass_i == 0 ? cls : iid;
                if (!src) continue;
                for (const unsigned char* p = src; *p; p++) {
                    if (*p >= 0x80) has_high = 1;
                    if (low_len < (int64_t)sizeof(lowbuf) - 1)
                        lowbuf[low_len++] = (char)((*p >= 'A' && *p <= 'Z') ? *p + 32 : *p);
                    else { skip = 1; break; }
                }
                if (low_len < (int64_t)sizeof(lowbuf) - 1 && pass_i == 0)
                    lowbuf[low_len++] = ' ';
            }
            lowbuf[low_len] = 0;
            if (skip || has_high) nonascii = 1;
            int is_chrome = 0;
            if (!skip) {
                for (int64_t q = 0; q < n_patterns; q++) {
                    if (strstr(lowbuf, patterns[q])) { is_chrome = 1; break; }
                }
            }
            if (!is_chrome && !skip) {
                int excluded = 0;
                for (int e = 0; e < (int)(sizeof(EXCLUDED) / sizeof(EXCLUDED[0])); e++)
                    if (tag_is(nd, EXCLUDED[e])) { excluded = 1; break; }
                if (!excluded) {
                    int64_t score = g_infos[i].score;
                    if (score > best_key && score > 0) {
                        best_key = score;
                        best = nd;
                    }
                }
            }
        }
        for (xnode_t* c = nd->children; c; c = c->next)
            if (c->type == XML_ELEMENT_NODE) {
                if (sp >= stack_cap) {
                    stack_cap *= 2;
                    stack = realloc(stack, (size_t)stack_cap * sizeof(xnode_t*));
                }
                stack[sp++] = c;
            }
    }
    *(void**)winner_out = best;
    *nonascii_out = nonascii;
    /* the winner's path from root: the index among the parent's NON-TEXT
     * children (lxml's element[i] indexing excludes text nodes, which
     * live in .text/.tail); root itself = depth 0 */
    xnode_t* nd = best;
    int d = 0;
    while (nd != root && d < 256) {
        int64_t pos = 0;
        for (xnode_t* c = nd->parent->children; c; c = c->next) {
            if (c == nd) break;
            if (c->type != XML_TEXT_NODE) pos++;
        }
        path_out[d++] = (int32_t)pos;
        nd = nd->parent;
    }
    /* reverse into root-first order */
    for (int q = 0; q < d / 2; q++) {
        int32_t t = path_out[q];
        path_out[q] = path_out[d - 1 - q];
        path_out[d - 1 - q] = t;
    }
    *path_len_out = d;
    free(stack);
    free(g_slots); g_slots = NULL;
    free(g_infos); g_infos = NULL;
    return 0;
}

