/*
 * External scanner for tree-sitter-lean.
 *
 * Lean uses line breaks and columns to end statements, so this scanner keeps
 * a stack of block columns and emits three zero-width tokens:
 *
 *   _indent   opens a block where the grammar allows one, at the column of
 *             the next line. Inside a block, the new block can start at
 *             the same column, as after `else` in
 *             `if c then x else` followed by the rest of the block.
 *   _newline  separates two statements when a line starts at the column of
 *             the innermost block.
 *   _dedent   closes the innermost block when a line starts to its left,
 *             or before a token that the block can't contain, such as `)`.
 *
 * A line at a greater column continues the statement above it, as it does
 * in Lean. So does a line that starts with an operator or `|`.
 *
 * The scanner also lexes three tokens whose contents get no structure:
 * nested block comments (`/- ... -/`), syntax quotations (`` `( ... ) ``)
 * and tactics. A tactic runs to the end of its line, along with any
 * following lines that continue it, and stops early at a bracket it didn't
 * open.
 */

#include "tree_sitter/alloc.h"
#include "tree_sitter/array.h"
#include "tree_sitter/parser.h"

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum TokenType {
  INDENT,
  DEDENT,
  NEWLINE,
  BLOCK_COMMENT,
  SYNTAX_QUOTATION,
  TACTIC,
  COMMAND_START,
  KW_THEN,
  KW_ELSE,
  KW_CATCH,
  KW_FINALLY,
  ERROR_SENTINEL,
};

typedef struct {
  Array(uint16_t) indents;
} Scanner;

static inline void advance(TSLexer *lexer) { lexer->advance(lexer, false); }
static inline void skip(TSLexer *lexer) { lexer->advance(lexer, true); }

static bool is_word_char(int32_t c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' ||
         c == '\'' || c == '!' || c == '?' || c >= 0x80;
}

// Words that start a command or end a declaration's body. A line that starts
// with one of them closes every open block.
static const char *const CLOSING_WORDS[] = {
    "abbrev", "attribute", "axiom", "class", "declare_syntax_cat", "decreasing_by", "def",
    "deriving", "end", "example", "import", "inductive", "infix", "infixl", "infixr",
    "instance", "lemma", "macro", "macro_rules", "mutual", "namespace", "noncomputable",
    "notation", "opaque", "open", "partial", "postfix", "prefix", "private", "protected",
    "section", "set_option", "structure", "syntax", "termination_by", "theorem",
    "universe", "unsafe", "variable", "where", NULL,
};

// Words that end a block when they appear in the middle of a line.
static const char *const INLINE_CLOSING_WORDS[] = {
    "where", "termination_by", "decreasing_by", "deriving", NULL,
};

// Words that continue the statement on the line above.
static const char *const CONTINUING_WORDS[] = {
    "with", "do", "in", "from", "using", "at", "extends", NULL,
};

// Words that start an expression, so they can't name a command.
static const char *const EXPRESSION_WORDS[] = {
    "if", "match", "fun", "let", "have", "show", "do", "by", "for", "while", "return", "try", NULL,
};

static bool word_in(const char *word, const char *const *list) {
  for (int i = 0; list[i]; i++) {
    if (strcmp(word, list[i]) == 0) return true;
  }
  return false;
}

static bool is_closer(int32_t c) {
  return c == ')' || c == ']' || c == '}' || c == 0x27e9 /* ⟩ */ || c == ',' || c == 0x2984 /* ⦄ */;
}

static bool is_operator_start(int32_t c) {
  switch (c) {
    case '+': case '*': case '/': case '%': case '^': case '=': case '<': case '>':
    case '&': case '|': case ':': case '$': case '-': case '\\':
    case 0x2218: /* ∘ */ case 0x00d7: /* × */ case 0x2192: /* → */ case 0x2194: /* ↔ */
    case 0x2227: /* ∧ */ case 0x2228: /* ∨ */ case 0x2264: /* ≤ */ case 0x2265: /* ≥ */
    case 0x2260: /* ≠ */ case 0x2223: /* ∣ */ case 0x2208: /* ∈ */ case 0x2209: /* ∉ */
    case 0x222a: /* ∪ */ case 0x2229: /* ∩ */ case 0x2286: /* ⊆ */ case 0x25b8: /* ▸ */
    case 0x21a6: /* ↦ */
      return true;
    default:
      return false;
  }
}

#define WORD_SIZE 24

// Reads a word into a buffer of WORD_SIZE characters. Returns false if the
// next character doesn't start a word.
static bool read_word(TSLexer *lexer, char *word) {
  int32_t c = lexer->lookahead;
  if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_' || c == '#' || c == '@')) {
    return false;
  }
  int len = 0;
  while (is_word_char(lexer->lookahead) || (len == 0 && (lexer->lookahead == '#' || lexer->lookahead == '@'))) {
    if (len < WORD_SIZE - 1) word[len] = (char)lexer->lookahead;
    len++;
    advance(lexer);
  }
  // `@[` starts an attribute, which starts a command.
  if (len == 1 && word[0] == '@' && lexer->lookahead == '[') {
    strcpy(word, "private");
    return true;
  }
  if (len >= WORD_SIZE - 1) len = WORD_SIZE - 1;
  word[len] = '\0';
  // A dotted name such as `end.foo` isn't the keyword.
  if (lexer->lookahead == '.') word[0] = '\0';
  if (word[0] == '#' && len > 1) strcpy(word, "#command");
  return true;
}

// Finishes a block comment. The lexer has consumed its `/` and is at the `-`.
static bool finish_block_comment(TSLexer *lexer) {
  advance(lexer);
  unsigned depth = 1;
  while (depth > 0 && !lexer->eof(lexer)) {
    int32_t c = lexer->lookahead;
    advance(lexer);
    if (c == '/' && lexer->lookahead == '-') {
      advance(lexer);
      depth++;
    } else if (c == '-' && lexer->lookahead == '/') {
      advance(lexer);
      depth--;
    }
  }
  lexer->mark_end(lexer);
  lexer->result_symbol = BLOCK_COMMENT;
  return true;
}

// Consumes a syntax quotation. The lexer is just past its opening backtick.
static bool scan_quotation(TSLexer *lexer) {
  if (lexer->lookahead != '(') return false;
  advance(lexer);
  unsigned depth = 1;
  while (depth > 0) {
    if (lexer->eof(lexer)) return false;
    int32_t c = lexer->lookahead;
    advance(lexer);
    if (c == '(') {
      depth++;
    } else if (c == ')') {
      depth--;
    } else if (c == '"') {
      while (!lexer->eof(lexer) && lexer->lookahead != '"') {
        if (lexer->lookahead == '\\') advance(lexer);
        advance(lexer);
      }
      advance(lexer);
    }
  }
  lexer->mark_end(lexer);
  lexer->result_symbol = SYNTAX_QUOTATION;
  return true;
}

static bool is_opener(int32_t c) {
  return c == '(' || c == '[' || c == '{' || c == 0x27e8 /* ⟨ */ || c == 0x2983 /* ⦃ */;
}

// Consumes one tactic. `top` is the column of the innermost block, and
// lines indented past it continue the tactic.
static bool scan_tactic(TSLexer *lexer, uint16_t top) {
  unsigned depth = 0;
  bool consumed = false;
  for (;;) {
    if (lexer->eof(lexer)) break;
    int32_t c = lexer->lookahead;
    if (c == '\n') {
      if (depth == 0) {
        // Look at the next line that has code on it.
        uint32_t column = 0;
        while (lexer->lookahead == '\n' || lexer->lookahead == ' ' || lexer->lookahead == '\t' ||
               lexer->lookahead == '\r') {
          if (lexer->lookahead == '\n') column = 0;
          else if (lexer->lookahead != '\r') column++;
          advance(lexer);
        }
        if (lexer->eof(lexer)) break;
        int32_t d = lexer->lookahead;
        bool continues = column > top || (column == top && (d == '|' || (is_operator_start(d) && d != '-')));
        if (!continues && column == top && d >= 'a' && d <= 'z') {
          char word[WORD_SIZE] = {0};
          read_word(lexer, word);
          continues = word_in(word, CONTINUING_WORDS);
        }
        if (!continues) break;
        continue;
      }
      advance(lexer);
      continue;
    }
    if (depth == 0 && (is_closer(c) || c == ';')) break;
    if (is_opener(c)) depth++;
    if (is_closer(c) && c != ',') depth--;
    advance(lexer);
    if (c == '"') {
      while (!lexer->eof(lexer) && lexer->lookahead != '"' && lexer->lookahead != '\n') {
        if (lexer->lookahead == '\\') advance(lexer);
        advance(lexer);
      }
      advance(lexer);
    } else if (c == '-' && lexer->lookahead == '-') {
      while (!lexer->eof(lexer) && lexer->lookahead != '\n') advance(lexer);
      continue;
    } else if (c == '/' && lexer->lookahead == '-') {
      advance(lexer);
      unsigned comment_depth = 1;
      while (comment_depth > 0 && !lexer->eof(lexer)) {
        int32_t e = lexer->lookahead;
        advance(lexer);
        if (e == '/' && lexer->lookahead == '-') {
          advance(lexer);
          comment_depth++;
        } else if (e == '-' && lexer->lookahead == '/') {
          advance(lexer);
          comment_depth--;
        }
      }
    }
    if (c != ' ' && c != '\t' && c != '\r') {
      consumed = true;
      lexer->mark_end(lexer);
    }
  }
  if (!consumed) return false;
  lexer->result_symbol = TACTIC;
  return true;
}

static bool dedent(Scanner *scanner, TSLexer *lexer) {
  array_pop(&scanner->indents);
  lexer->result_symbol = DEDENT;
  return true;
}

static int keyword_symbol(const char *word) {
  if (strcmp(word, "then") == 0) return KW_THEN;
  if (strcmp(word, "else") == 0) return KW_ELSE;
  if (strcmp(word, "catch") == 0) return KW_CATCH;
  if (strcmp(word, "finally") == 0) return KW_FINALLY;
  return -1;
}

static bool scan(Scanner *scanner, TSLexer *lexer, const bool *valid_symbols) {
  bool error_recovery = valid_symbols[ERROR_SENTINEL];
  lexer->mark_end(lexer);

  bool found_end_of_line = false;
  bool skipped_line_comment = false;
  bool line_starts_with_minus = false;
  int32_t first_comment_column = -1;
  uint32_t column = 0;

  for (;;) {
    int32_t c = lexer->lookahead;
    if (c == '\n') {
      found_end_of_line = true;
      column = 0;
      skip(lexer);
    } else if (c == ' ' || c == '\t') {
      column++;
      skip(lexer);
    } else if (c == '\r' || c == '\f' || c == 0xfeff) {
      skip(lexer);
    } else if (c == '-' && found_end_of_line && !error_recovery) {
      skip(lexer);
      if (lexer->lookahead == '-') {
        if (first_comment_column < 0) first_comment_column = (int32_t)column;
        skipped_line_comment = true;
        while (!lexer->eof(lexer) && lexer->lookahead != '\n') skip(lexer);
      } else {
        line_starts_with_minus = true;
        break;
      }
    } else {
      break;
    }
  }

  bool at_eof = lexer->eof(lexer);
  bool has_block = scanner->indents.size > 0;
  uint16_t top = has_block ? *array_back(&scanner->indents) : 0;
  bool can_dedent = valid_symbols[DEDENT] && has_block && !error_recovery;

  if (!error_recovery && (found_end_of_line || at_eof)) {
    if (at_eof) {
      if (can_dedent) return dedent(scanner, lexer);
      return false;
    }

    if (column < top && can_dedent && (first_comment_column < 0 || first_comment_column < top)) {
      return dedent(scanner, lexer);
    }

    if (line_starts_with_minus) return false;

    int32_t c = lexer->lookahead;

    if (valid_symbols[TACTIC] && !is_closer(c) && !(c == '/' || c == '-')) {
      if (valid_symbols[INDENT] && (column > top || (column == top && top > 0))) {
        array_push(&scanner->indents, (uint16_t)column);
        lexer->result_symbol = INDENT;
        return true;
      }
      if (column < top) return false;
      return scan_tactic(lexer, top);
    }

    if (c == '/') {
      advance(lexer);
      if (lexer->lookahead == '-') {
        if (skipped_line_comment) return false;
        return finish_block_comment(lexer);
      }
      return false;
    }

    if (is_closer(c)) {
      if (can_dedent) return dedent(scanner, lexer);
      return false;
    }

    if (is_operator_start(c)) return false;

    char word[WORD_SIZE] = {0};
    bool is_word = read_word(lexer, word);
    if (is_word && word[0] != '\0') {
      int keyword = keyword_symbol(word);
      if (keyword >= 0) {
        if (valid_symbols[keyword]) return false;
        if (can_dedent) return dedent(scanner, lexer);
        return false;
      }
      if (word_in(word, CLOSING_WORDS) || strcmp(word, "#command") == 0) {
        if (valid_symbols[INDENT] && column > top) {
          array_push(&scanner->indents, (uint16_t)column);
          lexer->result_symbol = INDENT;
          return true;
        }
        if (can_dedent) return dedent(scanner, lexer);
        return false;
      }
      if (word_in(word, CONTINUING_WORDS)) return false;
      if (valid_symbols[COMMAND_START] && column == 0 && !has_block && word[0] != '#' &&
          !word_in(word, EXPRESSION_WORDS)) {
        lexer->result_symbol = COMMAND_START;
        return true;
      }
    }

    if (valid_symbols[INDENT] && (column > top || (column == top && top > 0))) {
      array_push(&scanner->indents, (uint16_t)column);
      lexer->result_symbol = INDENT;
      return true;
    }

    if (column == top && has_block && valid_symbols[NEWLINE]) {
      lexer->result_symbol = NEWLINE;
      return true;
    }

    if (is_word || c != '`') return false;
  } else if (!error_recovery) {
    int32_t c = lexer->lookahead;
    // A comment can come before the tactic, so let it be lexed first.
    if (valid_symbols[TACTIC] && !is_closer(c) && c != ';' && c != '-' && c != '/') {
      return scan_tactic(lexer, top);
    }
    if (is_closer(c)) {
      if (can_dedent) return dedent(scanner, lexer);
      return false;
    }
    if ((c >= 'a' && c <= 'z')) {
      char word[WORD_SIZE] = {0};
      read_word(lexer, word);
      int keyword = keyword_symbol(word);
      if (keyword >= 0 && !valid_symbols[keyword] && can_dedent) return dedent(scanner, lexer);
      if (word_in(word, INLINE_CLOSING_WORDS) && can_dedent) return dedent(scanner, lexer);
      return false;
    }
  }

  int32_t c = lexer->lookahead;
  if (c == '/') {
    advance(lexer);
    if (lexer->lookahead != '-') return false;
    return finish_block_comment(lexer);
  }
  if (c == '`' && valid_symbols[SYNTAX_QUOTATION]) {
    advance(lexer);
    return scan_quotation(lexer);
  }
  return false;
}

void *tree_sitter_lean_external_scanner_create(void) {
  Scanner *scanner = ts_calloc(1, sizeof(Scanner));
  array_init(&scanner->indents);
  return scanner;
}

void tree_sitter_lean_external_scanner_destroy(void *payload) {
  Scanner *scanner = (Scanner *)payload;
  array_delete(&scanner->indents);
  ts_free(scanner);
}

unsigned tree_sitter_lean_external_scanner_serialize(void *payload, char *buffer) {
  Scanner *scanner = (Scanner *)payload;
  unsigned size = scanner->indents.size * sizeof(uint16_t);
  if (size > TREE_SITTER_SERIALIZATION_BUFFER_SIZE) size = TREE_SITTER_SERIALIZATION_BUFFER_SIZE / sizeof(uint16_t) * sizeof(uint16_t);
  if (size > 0) memcpy(buffer, scanner->indents.contents, size);
  return size;
}

void tree_sitter_lean_external_scanner_deserialize(void *payload, const char *buffer, unsigned length) {
  Scanner *scanner = (Scanner *)payload;
  array_clear(&scanner->indents);
  unsigned count = length / sizeof(uint16_t);
  if (count > 0) {
    array_reserve(&scanner->indents, count);
    memcpy(scanner->indents.contents, buffer, count * sizeof(uint16_t));
    scanner->indents.size = count;
  }
}

bool tree_sitter_lean_external_scanner_scan(void *payload, TSLexer *lexer, const bool *valid_symbols) {
  return scan((Scanner *)payload, lexer, valid_symbols);
}
