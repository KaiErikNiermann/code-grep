struct Table {};

struct TableParser {
    static Table parse(const char* src);
    int count() const { return 0; }
};

Table TableParser::parse(const char* src) {
    Table t;
    (void)src;
    return t;
}
