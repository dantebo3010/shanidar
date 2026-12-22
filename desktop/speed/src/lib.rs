//! A plain C interface, so one build per system works with every Python version. The Python side, and the choice between the
//! two, is in shanidar/coordinator/vectors.py.

/// Eight 64-bit sums side by side: exact to the last decimals Python gives, and the compiler turns it into vector
/// instructions every 64-bit PC has.
fn dot(a: &[f32], b: &[f32]) -> f64 {
    let mut s = [0f64; 8];
    let (ca, cb) = (a.chunks_exact(8), b.chunks_exact(8));
    let rest: f64 = ca.remainder().iter().zip(cb.remainder()).map(|(x, y)| f64::from(*x) * f64::from(*y)).sum();
    for (x, y) in ca.zip(cb) {
        for i in 0..8 {
            s[i] += f64::from(x[i]) * f64::from(y[i]);
        }
    }
    s.iter().sum::<f64>() + rest
}

/// out[i] = query · vectors[i], for `n` vectors of `dim` numbers stored one after another. 0 means done.
///
/// # Safety
/// `query` holds `dim` numbers, `vectors` holds `n * dim`, and `out` has room for `n`.
#[no_mangle]
pub unsafe extern "C" fn shanidar_dots(query: *const f32, vectors: *const f32, dim: usize, n: usize, out: *mut f64) -> i32 {
    if query.is_null() || vectors.is_null() || out.is_null() || dim == 0 || !query.is_aligned() || !vectors.is_aligned() || !out.is_aligned() {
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
