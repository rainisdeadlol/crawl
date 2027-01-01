/* link_density_accel.c - C rewrite of trafilatura's link_density_test.
 *
 * Wired into crawl._internal.trafilatura_patches.apply() behind the
 * upstream source-shape guard, with a per-call Python fallback. The port is
 * differential-checked against trafilatura 2.4.0; one integer-division bug
 * in the short-link ratio was fixed in 21d857d.
 *
 * The function is a pure predicate over a subtree: it reads the element's
 * text, its <ref> descendants (trafilatura renames <a> to <ref>), and
 * returns the (boilerplate, short-with-links) decision.
 *
 * Fidelity notes:
 *   - text_content(): the doc-order concat of every text node in the
 *     subtree (libxml2 stores lxml's .text/.tail as text nodes);
 *     comments are skipped like lxml's itertext.
 *   - trim(s) is trafilatura's " ".join(s.split()): every comparison
 *     uses its LENGTH, computed as non-ws codepoints + words - 1, with
 *     codepoint (not byte) counting - Python len() counts codepoints.
 *   - whitespace is Unicode-aware via utf8proc (ZS/ZL/ZP + controls).
 *
 * Build: clang -O3 -shared -fPIC -o _link_density_bin.so link_density_accel.c -lutf8proc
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

typedef struct xattr {
    void* _private;
    int type;
    const unsigned char* name;
    struct xnode* children;
    struct xnode* last;
    struct xattr* next;
} xattr_t;

enum { XML_ELEMENT_NODE = 1, XML_TEXT_NODE = 3, XML_COMMENT_NODE = 8 };

static const unsigned char WS_TABLE[256] = {
    [' '] = 1, ['\t'] = 1, ['\n'] = 1, ['\r'] = 1,
    ['\f'] = 1, ['\v'] = 1,
    [0x1c] = 1, [0x1d] = 1, [0x1e] = 1, [0x1f] = 1,
};

static int cp_ws(utf8proc_int32_t cp) {
    if (cp < 0) return 0;
    if (cp < 0x80) return WS_TABLE[cp];
    if (cp == 0x85) return 1;
    utf8proc_category_t cat = utf8proc_category(cp);
    return cat == UTF8PROC_CATEGORY_ZS || cat == UTF8PROC_CATEGORY_ZL ||
           cat == UTF8PROC_CATEGORY_ZP;
}

static int tag_is(const xnode_t* nd, const char* name) {
    return nd->name && strcmp((const char*)nd->name, name) == 0;
}

/* len(" ".join(s.split())): non-ws codepoints + words - 1 (Python len()
 * counts codepoints, so multibyte text must not inflate lengths) */
static int64_t collapsed_len(const unsigned char* s, int64_t len) {
    int64_t nonws = 0, words = 0, in_word = 0;
    for (int64_t p = 0; p < len;) {
        utf8proc_int32_t cp = -1;
        utf8proc_ssize_t w = utf8proc_iterate(s + p, (utf8proc_ssize_t)(len - p), &cp);
        if (w < 1) w = 1;
        if (cp_ws(cp)) in_word = 0;
        else { nonws++; if (!in_word) words++; in_word = 1; }
        p += w;
    }
    return words ? nonws + words - 1 : 0;
}

/* text_content(): the doc-order concat of every text node in the
 * subtree, returned as a malloc'd NUL-terminated buffer. The walk is
 * recursive so the pieces concatenate in DOCUMENT order - a LIFO stack
 * reverses them, and the collapsed length is order-dependent (reversed
 * pieces fuse boundary words: 'words'+'content' becomes one word). */
static int st_overflow = 0;

static void st_walk(const xnode_t* nd, char** buf, int64_t* cap,
                    int64_t* len, int depth) {
    if (depth > 10000) { st_overflow = 1; return; }
    if (nd->type == XML_TEXT_NODE && nd->content) {
        int64_t bl = (int64_t)strlen((const char*)nd->content);
        if (*len + bl > *cap) {
            while (*len + bl > *cap) *cap *= 2;
            *buf = realloc(*buf, *cap);
        }
        memcpy(*buf + *len, nd->content, (size_t)bl);
        *len += bl;
    }
    for (const xnode_t* c = nd->children; c; c = c->next)
        st_walk(c, buf, cap, len, depth + 1);
}

static char* subtree_text(const xnode_t* el, int64_t* out_len) {
    int64_t cap = 1024, len = 0;
    char* buf = malloc(cap);
    st_overflow = 0;
    st_walk(el, &buf, &cap, &len, 0);
    if (st_overflow) { free(buf); *out_len = -1; return NULL; }
    buf[len] = 0;
    *out_len = len;
    return buf;
}

static xnode_t* next_elem_sibling(const xnode_t* nd) {
    for (xnode_t* c = nd->next; c; c = c->next)
        if (c->type == XML_ELEMENT_NODE) return c;
    return NULL;
}

typedef struct { int64_t linklen, elemnum, shortelems; } linkinfo_t;

static linkinfo_t collect_link_info(xnode_t* const* links, int64_t n) {
    linkinfo_t r = {0, 0, 0};
    for (int64_t i = 0; i < n; i++) {
        int64_t tl;
        char* tc = subtree_text(links[i], &tl);
        int64_t L = collapsed_len((const unsigned char*)tc, tl);
        free(tc);
        if (L > 0) {
            r.linklen += L;
            r.elemnum++;
            if (L < 10) r.shortelems++;
        }
    }
    return r;
}

static int is_paragraph_listing(xnode_t* const* links, int64_t n) {
    for (int64_t i = 0; i < n; i++) {
        xnode_t* parent = links[i]->parent;
        if (!parent || !tag_is(parent, "p")) return 0;
        int64_t refs = 0;
        for (xnode_t* c = parent->children; c; c = c->next)
            if (c->type == XML_ELEMENT_NODE && tag_is(c, "ref")) refs++;
        if (refs > 1) return 0;
    }
    return 1;
}

/* the doc-order collector: text pieces + ref descendants + the graphic
 * flag in one recursive walk (LIFO stacks reverse the pieces, and the
 * collapsed length is order-dependent) */
static int ld_overflow = 0;

static void ld_walk(const xnode_t* nd, xnode_t*** links, int64_t* rn,
                    int64_t* rcap, int* has_graphic,
                    const unsigned char*** pieces, int64_t** plens,
                    int64_t* pn, int64_t* pcap, int depth, int is_root) {
    if (depth > 10000) { ld_overflow = 1; return; }
    if (nd->type == XML_TEXT_NODE && nd->content) {
        if (*pn >= *pcap) {
            *pcap *= 2;
            *pieces = realloc(*pieces, (size_t)*pcap * sizeof(const unsigned char*));
            *plens = realloc(*plens, (size_t)*pcap * sizeof(int64_t));
        }
        (*pieces)[*pn] = nd->content;
        (*plens)[*pn] = (int64_t)strlen((const char*)nd->content);
        (*pn)++;
        return;
    }
    if (nd->type != XML_ELEMENT_NODE) return;
    /* iterdescendants excludes the element itself: the root of the walk
     * is never a link/graphic hit */
    if (!is_root) {
        if (tag_is(nd, "ref")) {
            if (*rn >= *rcap) {
                *rcap *= 2;
                *links = realloc(*links, (size_t)*rcap * sizeof(xnode_t*));
            }
            (*links)[(*rn)++] = (xnode_t*)nd;
        } else if (tag_is(nd, "graphic")) {
            *has_graphic = 1;
        }
    }
    for (const xnode_t* c = nd->children; c; c = c->next)
        ld_walk(c, links, rn, rcap, has_graphic, pieces, plens, pn, pcap,
                depth + 1, 0);
}

int ld_decide(xnode_t* el, int favor_precision,
              int* out_result, int* out_short);

/* the ported link_density_test (the upstream predicate) */
int link_density(const void* el_cnode, int favor_precision,
                 int* out_result, int* out_short) {
    return ld_decide((xnode_t*)el_cnode, favor_precision, out_result, out_short);
}

/* the decision core: the upstream link_density_test body */
int ld_decide(xnode_t* el, int favor_precision,
              int* out_result, int* out_short) {
    int64_t rcap = 64, rn = 0;
    xnode_t** links = malloc(rcap * sizeof(xnode_t*));
    int has_graphic = 0;
    int64_t pcap = 256, pn = 0;
    const unsigned char** pieces = malloc(pcap * sizeof(const unsigned char*));
    int64_t* plens = malloc(pcap * sizeof(int64_t));
    ld_overflow = 0;
    ld_walk(el, &links, &rn, &rcap, &has_graphic, &pieces, &plens, &pn,
            &pcap, 0, 1);
    int result = 0, short_flag = 0;
    if (rn != 0 && !has_graphic && !ld_overflow) {
        /* text_content(): the pieces are in doc order, append in order */
        int64_t cap = 1024, len = 0;
        char* buf = malloc(cap);
        for (int64_t q = 0; q < pn; q++) {
            if (len + plens[q] > cap) {
                while (len + plens[q] > cap) cap *= 2;
                buf = realloc(buf, cap);
            }
            memcpy(buf + len, pieces[q], (size_t)plens[q]);
            len += plens[q];
        }
        int64_t el_len = collapsed_len((const unsigned char*)buf, len);
        if (rn == 1) {
            int64_t lt_len;
            char* lt = subtree_text(links[0], &lt_len);
            int64_t link_text = collapsed_len((const unsigned char*)lt, lt_len);
            free(lt);
            int len_threshold = favor_precision ? 10 : 100;
            if (link_text > len_threshold && link_text > el_len * 0.9) {
                result = 1;
                short_flag = 0;
                free(buf);
                goto done;
            }
        }
        int limitlen;
        if (tag_is(el, "p")) {
            limitlen = next_elem_sibling(el) ? 30 : 60;
        } else if (!next_elem_sibling(el)) {
            limitlen = 300;
        } else {
            limitlen = 100;
        }
        if (el_len < limitlen) {
            linkinfo_t li = collect_link_info(links, rn);
            if (li.elemnum == 0) {
                result = 1;
                short_flag = 0;
                free(buf);
                goto done;
            }
            result = li.linklen > el_len * 0.8 ||
                     (li.elemnum > 1 &&
                      (double)li.shortelems / (double)li.elemnum > 0.8 &&
                      li.linklen > el_len * 0.02);
            short_flag = 1;
        } else if (rn > 4) {
            linkinfo_t li = collect_link_info(links, rn);
            if (li.linklen > el_len * 0.9 && li.linklen < 100 * li.elemnum &&
                !is_paragraph_listing(links, rn)) {
                result = 1;
                short_flag = 0;
            }
        }
        free(buf);
    }
done:
    free(pieces);
    free(plens);
    free(links);
    *out_result = result;
    *out_short = short_flag;
    return 0;
}

/* Python len(elem.text_content()): the codepoint count of the doc-order
 * text concat, no whitespace games (the prune_unwanted_nodes guard
 * uses raw lengths). ASCII fast path: one increment per byte. */
static int64_t cp_count_ascii(const unsigned char* s, int64_t len) {
    int64_t n = 0, p = 0;
    while (p < len) {
        if (s[p] < 0x80) { p++; n++; continue; }
        utf8proc_int32_t cp = -1;
        utf8proc_ssize_t w = utf8proc_iterate(s + p, (utf8proc_ssize_t)(len - p), &cp);
        p += w >= 1 ? w : 1;
        n++;
    }
    return n;
}

static int64_t text_len_walk(const xnode_t* nd, int depth) {
    if (depth > 10000) return -1;
    int64_t total = 0;
    if (nd->type == XML_TEXT_NODE && nd->content) {
        int64_t bl = (int64_t)strlen((const char*)nd->content);
        int64_t r = cp_count_ascii(nd->content, bl);
        if (r < 0) return -1;
        total += r;
    }
    for (const xnode_t* c = nd->children; c; c = c->next) {
        int64_t r = text_len_walk(c, depth + 1);
        if (r < 0) return -1;
        total += r;
    }
    return total;
}

/* the ported len(elem.text_content()); negative = an unreplicable shape */
int64_t text_len_c(const void* el_cnode) {
    return text_len_walk((xnode_t*)el_cnode, 0);
}
