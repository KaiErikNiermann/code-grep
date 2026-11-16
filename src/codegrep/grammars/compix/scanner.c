// External scanner for compix. Stateless: every decision uses the lookahead
// and the set of valid symbols.

#include "tree_sitter/parser.h"

#include <stdbool.h>
#include <string.h>

enum TokenType {
    TERMINATOR,
    GLUE,
    OR_KW,
    INDEX_LB,
    TDQ_OPEN,
    TDQ_CONTENT,
    TDQ_CLOSE,
    TRAW_OPEN,
    TRAW_CONTENT,
    TRAW_CLOSE,
    CHAIN_DOT,
};

void *tree_sitter_compix_external_scanner_create(void) { return NULL; }
void tree_sitter_compix_external_scanner_destroy(void *payload) { (void)payload; }
unsigned tree_sitter_compix_external_scanner_serialize(void *payload, char *buffer) {
    (void)payload;
    (void)buffer;
    return 0;
}
void tree_sitter_compix_external_scanner_deserialize(void *payload, const char *buffer,
                                                     unsigned length) {
    (void)payload;
    (void)buffer;
    (void)length;
}

static inline void advance(TSLexer *l) { l->advance(l, false); }
static inline void skip(TSLexer *l) { l->advance(l, true); }
static inline bool is_blank(int32_t c) { return c == ' ' || c == '\t' || c == '\f'; }
static inline bool is_alnum(int32_t c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
           c == '_';
}

// A character that can continue a command word glued to the previous part.
static bool is_word_char(int32_t c) {
    return is_alnum(c) || (c != 0 && strchr("./:,=+%^@!-'\"$\\*?[", (int)c) != NULL);
}

// The body of a triple-quoted string opened with quote q. A closing line is
// one whose first non-blank text is three q. In a `"""` string the scanner
// stops at `$` and `\` so the grammar can lex the expansions and escapes.
static bool scan_triple_body(TSLexer *l, int32_t q, bool interpolating, bool want_content,
                             bool want_close, int content_tok, int close_tok) {
    bool has = false;
    for (;;) {
        int32_t c = l->lookahead;
        if (c == 0) {
            if (!has || !want_content) return false;
            l->mark_end(l);
            l->result_symbol = content_tok;
            return true;
        }
        if (interpolating && (c == '$' || c == '\\')) {
            if (!has || !want_content) return false;
            l->mark_end(l);
            l->result_symbol = content_tok;
            return true;
        }
        if (c == '\n') {
            l->mark_end(l);
            advance(l);
            while (is_blank(l->lookahead) || l->lookahead == '\r') advance(l);
            int n = 0;
            while (n < 3 && l->lookahead == q) {
                advance(l);
                n++;
            }
            if (n == 3) {
                if (has) {
                    if (!want_content) return false;
                    l->result_symbol = content_tok;
                    return true;  // ends at the mark before the newline
                }
                if (!want_close) return false;
                l->mark_end(l);
                l->result_symbol = close_tok;
                return true;
            }
            has = true;
            continue;
        }
        has = true;
        advance(l);
    }
}

// After an opening of three q and blanks: only a line end may follow.
static bool scan_triple_open(TSLexer *l, int32_t q, int tok) {
    for (int i = 0; i < 3; i++) {
        if (l->lookahead != q) return false;
        advance(l);
    }
    while (is_blank(l->lookahead)) advance(l);
    if (l->lookahead != '\n' && l->lookahead != '\r' && l->lookahead != 0) return false;
    l->mark_end(l);
    l->result_symbol = tok;
    return true;
}

static bool word_ahead(TSLexer *l, const char *w) {
    for (const char *p = w; *p; p++) {
        if (l->lookahead != *p) return false;
        advance(l);
    }
    return !is_alnum(l->lookahead);
}

// After a `.` (already marked as the token end): an identifier glued to `(`.
static bool name_and_paren(TSLexer *l) {
    if (!(is_alnum(l->lookahead) && !(l->lookahead >= '0' && l->lookahead <= '9'))) return false;
    while (is_alnum(l->lookahead)) advance(l);
    return l->lookahead == '(';
}

// After a newline: is the next code line one that starts with else or elif
// (the real parser skips newlines before them)?
static bool else_follows(TSLexer *l) {
    for (;;) {
        while (is_blank(l->lookahead) || l->lookahead == '\r' || l->lookahead == '\n')
            advance(l);
        if (l->lookahead == '#') {
            while (l->lookahead != '\n' && l->lookahead != 0) advance(l);
            continue;
        }
        break;
    }
    if (l->lookahead != 'e') return false;
    advance(l);
    if (l->lookahead == 'l') {
        advance(l);
        if (l->lookahead == 's') {
            advance(l);
            if (l->lookahead != 'e') return false;
            advance(l);
            return !is_alnum(l->lookahead);
        }
        if (l->lookahead == 'i') {
            advance(l);
            if (l->lookahead != 'f') return false;
            advance(l);
            return !is_alnum(l->lookahead);
        }
    }
    return false;
}

bool tree_sitter_compix_external_scanner_scan(void *payload, TSLexer *l,
                                              const bool *valid) {
    (void)payload;

    if (valid[TDQ_CONTENT] || valid[TDQ_CLOSE]) {
        return scan_triple_body(l, '"', true, valid[TDQ_CONTENT], valid[TDQ_CLOSE],
                                TDQ_CONTENT, TDQ_CLOSE);
    }
    if (valid[TRAW_CONTENT] || valid[TRAW_CLOSE]) {
        return scan_triple_body(l, '\'', false, valid[TRAW_CONTENT], valid[TRAW_CLOSE],
                                TRAW_CONTENT, TRAW_CLOSE);
    }

    if (valid[INDEX_LB] && l->lookahead == '[') {
        advance(l);
        l->mark_end(l);
        l->result_symbol = INDEX_LB;
        return true;
    }
    if (valid[GLUE] && is_word_char(l->lookahead)) {
        l->mark_end(l);
        l->result_symbol = GLUE;
        return true;
    }

    // Inside brackets a newline is whitespace, so a chain may continue on the next line.
    if (valid[CHAIN_DOT] && !valid[TERMINATOR]) {
        while (is_blank(l->lookahead) || l->lookahead == '\n') skip(l);
    }
    while (is_blank(l->lookahead)) skip(l);

    // A `.name(` that continues a method chain, first on its line or inside brackets
    // (where the newline was already skipped). The token is zero-width: the dot follows.
    if (valid[CHAIN_DOT] && l->lookahead == '.') {
        l->mark_end(l);
        advance(l);
        if (name_and_paren(l)) {
            l->result_symbol = CHAIN_DOT;
            return true;
        }
        return false;
    }

    if (valid[TDQ_OPEN] && l->lookahead == '"') {
        if (scan_triple_open(l, '"', TDQ_OPEN)) return true;
        return false;
    }
    if (valid[TRAW_OPEN] && l->lookahead == '\'') {
        if (scan_triple_open(l, '\'', TRAW_OPEN)) return true;
        return false;
    }

    if (valid[OR_KW] && l->lookahead == 'o') {
        advance(l);
        if (l->lookahead != 'r') return false;
        advance(l);
        l->mark_end(l);
        while (is_blank(l->lookahead)) advance(l);
        if (l->lookahead != '{') return false;
        l->result_symbol = OR_KW;
        return true;
    }

    if (valid[TERMINATOR] && (l->lookahead == '\n' || l->lookahead == '\r')) {
        if (l->lookahead == '\r') advance(l);
        if (l->lookahead != '\n') return false;
        advance(l);
        while (is_blank(l->lookahead)) advance(l);
        // The token ends after the indentation, whichever of the two it turns out to be.
        l->mark_end(l);
        // The next line starts with `.name(`: the expression goes on.
        if (valid[CHAIN_DOT] && l->lookahead == '.') {
            advance(l);
            if (name_and_paren(l)) {
                l->result_symbol = CHAIN_DOT;
                return true;
            }
        }
        if (else_follows(l)) return false;
        l->result_symbol = TERMINATOR;
        return true;
    }
    return false;
}
