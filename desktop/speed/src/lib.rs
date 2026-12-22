//! A plain C interface, so one build per system works with every Python version. See ../speed.py for the Python side.

/// Eight sums side by side: the compiler turns this into vector instructions every 64-bit PC has.
fn dot(a: &[f32], b: &[f32]) -> f32 {
    let mut s = [0f32; 8];
    let (ca, cb) = (a.chunks_exact(8), b.chunks_exact(8));
    let rest: f32 = ca.remainder().iter().zip(cb.remainder()).map(|(x, y)| x * y).sum();
    for (x, y) in ca.zip(cb) {
        for i in 0..8 {
            s[i] += x[i] * y[i];
        }
    }
    s.iter().sum::<f32>() + rest
}

/// out[i] = query · vectors[i], for `n` vectors of `dim` numbers stored one after another.
///
/// # Safety
/// `query` holds `dim` numbers, `vectors` `n * dim`, and `out` has room for `n`. All are aligned to 4 bytes.
#[no_mangle]
pub unsafe extern "C" fn shanidar_dots(query: *const f32, vectors: *const f32, dim: usize, n: usize, out: *mut f32) -> i32 {
    if query.is_null() || vectors.is_null() || out.is_null() || dim == 0 || !vectors.is_aligned() || !query.is_aligned() {
        return -1;
    }
    let Some(total) = dim.checked_mul(n) else { return -1 };
    let (q, vs) = (std::slice::from_raw_parts(query, dim), std::slice::from_raw_parts(vectors, total));
    let out = std::slice::from_raw_parts_mut(out, n);
    for (o, v) in out.iter_mut().zip(vs.chunks_exact(dim)) {
        *o = dot(q, v);
    }
    0
}
