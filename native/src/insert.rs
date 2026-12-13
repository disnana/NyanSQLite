//! Lazy bindings for models which have already passed can_bind_fields_directly.
use pyo3::class::{PyTraverseError, PyVisit};
use pyo3::exceptions::{PyRuntimeError, PyStopIteration, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyIterator, PyList, PyString, PyTuple};

// Let PyTuple::new consume fallible values directly, without another row buffer.
struct Encoded<'py>(PyResult<Bound<'py, PyAny>>);

impl<'py> IntoPyObject<'py> for Encoded<'py> {
    type Target = PyAny;
    type Output = Bound<'py, PyAny>;
    type Error = PyErr;

    #[inline]
    fn into_pyobject(self, _: Python<'py>) -> PyResult<Self::Output> {
        self.0
    }
}

struct Inputs {
    fields: Py<PyTuple>,
    encoders: Py<PyDict>,
    objs: Py<PyList>,
}

#[pyclass(module = "nyansqlite_native")]
pub struct InsertRows {
    pending: Option<Inputs>,
    objects: Option<Py<PyIterator>>,
    plan: Vec<(Py<PyString>, Py<PyAny>)>,
}

impl InsertRows {
    fn next_row<'py>(&mut self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyTuple>>> {
        // Like the Python generator, snapshot the encoders at first consumption.
        if let Some(inputs) = self.pending.take() {
            let fields = inputs.fields.bind(py);
            let encoders = inputs.encoders.bind(py).as_any();
            self.plan.reserve(fields.len());
            for field in fields.try_iter()? {
                let name = field?.cast_into::<PyString>()?;
                let encode = encoders.get_item(&name)?;
                self.plan.push((name.unbind(), encode.unbind()));
            }
            self.objects = Some(inputs.objs.bind(py).try_iter()?.unbind());
        }

        let Some(objects) = &self.objects else {
            return Ok(None);
        };
        let Some(obj) = objects.bind(py).clone().next() else {
            return Ok(None);
        };
        let obj = obj?;
        let values = self.plan.iter().map(|(name, encode)| {
            Encoded(
                obj.getattr(name.bind(py))
                    .and_then(|value| encode.bind(py).call1((value,))),
            )
        });
        PyTuple::new(py, values).map(Some)
    }
}

#[pymethods]
impl InsertRows {
    fn __iter__(slf: Py<Self>) -> Py<Self> {
        slf
    }

    fn __next__<'py>(slf: &Bound<'py, Self>) -> PyResult<Option<Bound<'py, PyTuple>>> {
        let py = slf.py();
        let mut rows = slf
            .try_borrow_mut()
            .map_err(|_| PyValueError::new_err("generator already executing"))?;
        let result = rows.next_row(py);
        if !matches!(result, Ok(Some(_))) {
            rows.__clear__();
        }
        result.map_err(|err| {
            // PEP 479: a callback's StopIteration must abort the transaction,
            // never signal successful completion of a partially encoded batch.
            if err.is_instance_of::<PyStopIteration>(py) {
                let error = PyRuntimeError::new_err("generator raised StopIteration");
                error.set_cause(py, Some(err));
                error
            } else {
                err
            }
        })
    }

    fn close(&mut self) {
        self.__clear__();
    }

    fn __traverse__(&self, visit: PyVisit<'_>) -> Result<(), PyTraverseError> {
        if let Some(inputs) = &self.pending {
            visit.call(&inputs.fields)?;
            visit.call(&inputs.encoders)?;
            visit.call(&inputs.objs)?;
        }
        visit.call(&self.objects)?;
        for (name, encode) in &self.plan {
            visit.call(name)?;
            visit.call(encode)?;
        }
        Ok(())
    }

    fn __clear__(&mut self) {
        self.pending = None;
        self.objects = None;
        self.plan = Vec::new();
    }
}

/// Stream one SQL parameter tuple per object in declared field order.
#[pyfunction]
pub fn insert_rows(fields: Py<PyTuple>, encoders: Py<PyDict>, objs: Py<PyList>) -> InsertRows {
    InsertRows {
        pending: Some(Inputs {
            fields,
            encoders,
            objs,
        }),
        objects: None,
        plan: Vec::new(),
    }
}
