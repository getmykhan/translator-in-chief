use canon::buffer::*;

fn dispatch(req: &J) -> J {
    let mut b = TextBuffer::new(&arg_str(&req["args"][0]));
    let mut steps = Vec::new();
    for op in req["ops"].as_array().unwrap() {
        let x = &op[1];
        steps.push(match op[0].as_str().unwrap() {
            "getText" => ok(json!(b.get_text())),
            "insert" => res(b.insert(arg_i64(&x[0]), &arg_str(&x[1])), |_| J::Null),
            "delete" => res(b.delete(arg_i64(&x[0]), arg_i64(&x[1])), |v| json!(v)),
            "replace" => res(b.replace(arg_i64(&x[0]), arg_i64(&x[1]), &arg_str(&x[2])), |v| json!(v)),
            "undo" => ok(json!(b.undo())),
            "redo" => ok(json!(b.redo())),
            "lineCol" => res(b.line_col(arg_i64(&x[0])), |(l, c)| json!([l, c])),
            "offsetOf" => res(b.offset_of(arg_i64(&x[0]), arg_i64(&x[1])), |v| json!(v)),
            "wordAt" => res(b.word_at(arg_i64(&x[0])), |v| json!(v)),
            _ => unknown(),
        });
    }
    ok(J::Array(steps))
}
