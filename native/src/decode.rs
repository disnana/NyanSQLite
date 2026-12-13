//! Call existing column decoders and the registered validator in query order.
use pyo3::{
    prelude::*,
    types::{PyDict, PyList, PyString, PyTuple},
};

type Column<'py> = (Bound<'py, PyString>, Option<Bound<'py, PyAny>>);

#[inline]
fn decode_into<'py>(
    data: &Bound<'py, PyDict>,
    (name, decode): &Column<'py>,
    value: &Bound<'py, PyAny>,
    identity: &Bound<'py, PyAny>,
) -> PyResult<()> {
    if let Some(decode) = decode {
        // Only the exact pass-through function may skip the Python call.
        if decode.is(identity) {
            data.set_item(name, value)?;
        } else {
            data.set_item(name, decode.call1((value,))?)?;
        }
    }
    Ok(())
}

/// Mirror _from_rows after Python checks the validator's identity.
#[pyfunction]
pub fn decode_rows<'py>(
    decoders: Vec<Column<'py>>,
    rows: &Bound<'py, PyList>,
    validate: &Bound<'py, PyAny>,
    identity: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyList>> {
    let py = rows.py();
    let models = PyList::empty(py);
    for item in rows.try_iter()? {
        let row = item?;
        let data = PyDict::new(py);
        // Borrow tuple entries directly, but respect a custom row iterator.
        if let Ok(values) = row.cast_exact::<PyTuple>() {
            for (column, value) in decoders.iter().zip(values.iter_borrowed()) {
                decode_into(&data, column, &value, identity)?;
            }
        } else {
            for (column, value) in decoders.iter().zip(row.try_iter()?) {
                decode_into(&data, column, &value?, identity)?;
            }
        }
        // Validate immediately so a failure stops all later row callbacks.
        models.append(validate.call1((data,))?)?;
    }
    Ok(models)
}
