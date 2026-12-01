fn main() {
    let args: Vec<String> = std::env::args().collect();
    let flag = |name: &str| args.iter().position(|a| a == name).map(|i| args[i + 1].clone()).expect(name);
    polyglot_dest::daily_revenue(&flag("--in"), &flag("--out")).expect("daily revenue");
}
