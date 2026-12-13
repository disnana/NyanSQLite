//! Optional CPU-only helpers. All SQL and connection state stay with NyanSQLite.
#![forbid(unsafe_code)]
use pyo3::prelude::*;

mod decode;
mod insert;
mod keys;

#[pymodule]
fn nyansqlite_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", 1)?;
    module.add("__version__", "0.1.0a1")?;
    module.add_function(wrap_pyfunction!(keys::prepare_keys, module)?)?;
    module.add_function(wrap_pyfunction!(keys::restore_order, module)?)?;
    module.add_function(wrap_pyfunction!(insert::insert_rows, module)?)?;
    module.add_function(wrap_pyfunction!(decode::decode_rows, module)?)?;
    Ok(())
}
