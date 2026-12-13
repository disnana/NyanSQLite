//! Work on NyanSQLite's immutable tuple of requested keys. SQL stays in Python.
use pyo3::{
    exceptions::PyOverflowError,
    prelude::*,
    types::{PyBytes, PyDict, PyInt, PyList, PyNone, PyString, PyTuple, PyType},
};

/// Return distinct keys in first-seen order, or None for invalid input.
#[pyfunction]
pub fn prepare_keys<'py>(
    keys: &Bound<'py, PyTuple>,
    base: &Bound<'py, PyType>,
) -> PyResult<Option<Bound<'py, PyList>>> {
    let py = keys.py();
    let integer = base.is(py.get_type::<PyInt>());
    if !integer && !base.is(py.get_type::<PyString>()) && !base.is(py.get_type::<PyBytes>()) {
        return Ok(None);
    }
    // Borrow the original objects. Python's ordered dict keeps the first
    // equal key and can reuse cached string/bytes hashes without conversion.
    let seen = PyDict::new(py);
    let none = PyNone::get(py);
    for key in keys.iter_borrowed() {
        if !key.is_exact_instance(base) {
            return Ok(None);
        }
        if integer {
            if let Err(err) = key.extract::<i64>() {
                if err.is_instance_of::<PyOverflowError>(py) {
                    return Ok(None);
                }
                return Err(err);
            }
        }
        seen.set_item(key, none)?;
    }
    Ok(Some(seen.keys()))
}

// Let PyList::new fill an exact-sized Python list directly while preserving
// lookup errors. Only an absent key should become None.
struct Lookup<'py>(PyResult<Option<Bound<'py, PyAny>>>);

impl<'py> IntoPyObject<'py> for Lookup<'py> {
    type Target = PyAny;
    type Output = Bound<'py, PyAny>;
    type Error = PyErr;

    fn into_pyobject(self, py: Python<'py>) -> PyResult<Self::Output> {
        Ok(self.0?.unwrap_or_else(|| py.None().into_bound(py)))
    }
}

/// Restore every input position, sharing each decoded model across duplicates.
#[pyfunction]
pub fn restore_order<'py>(
    keys: &Bound<'py, PyTuple>,
    found: &Bound<'py, PyDict>,
) -> PyResult<Bound<'py, PyList>> {
    let rows = keys.iter_borrowed().map(|key| Lookup(found.get_item(key)));
    PyList::new(keys.py(), rows)
}
