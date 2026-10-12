#[serde(rename = "Foo")]
struct Foo {
    x: i32,
}
impl Foo {
    fn x(&self) -> i32 { self.x }
}
