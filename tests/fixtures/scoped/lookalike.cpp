struct Table {};

// Only OtherTableParser defines its parse out of line; TableParser's has no body here.
struct TableParser {
    static Table parse(const char* src);
};

struct OtherTableParser {
    static Table parse(const char* src);
};

Table OtherTableParser::parse(const char* src) {
    (void)src;
    return Table{};
}
