class AnonymizerError(Exception):
    """Base exception for anonymizer errors."""


class FileValidationError(AnonymizerError):
    """Raised when the uploaded file is invalid."""


class UnsupportedDocumentError(AnonymizerError):
    """Raised when a document type is not supported by the current phase."""


class DocumentTooLargeError(FileValidationError):
    """Raised when the uploaded document exceeds configured size limits."""


class TooManyPagesError(UnsupportedDocumentError):
    """Raised when the PDF exceeds configured page limits."""


class EmptyPdfError(UnsupportedDocumentError):
    """Raised when the PDF has no pages."""


class EncryptedPdfError(UnsupportedDocumentError):
    """Raised when the PDF is encrypted or password-protected."""


class ScannedPdfNotSupportedError(UnsupportedDocumentError):
    """Raised when the PDF appears to be scanned and OCR is required."""


class ProcessingError(AnonymizerError):
    """Raised when processing fails unexpectedly."""


class ProcessingTimeoutError(ProcessingError):
    """Un Word o un Excel tarda mas que office_timeout_s: se para, como el OCR."""


class OfficeTooLargeError(DocumentTooLargeError):
    """Word con demasiados parrafos o Excel con demasiadas celdas para tratarlo de una vez."""


class RedactionVerificationError(AnonymizerError):
    """Raised when residual PII is detected after redaction."""


class LegacyOfficeError(UnsupportedDocumentError):
    """Word o Excel del formato antiguo (.doc, .xls): hay que guardarlo como .docx/.xlsx."""


class OfficeMacrosError(UnsupportedDocumentError):
    """Word o Excel con macros (.docm, .xlsm): no se procesa codigo."""

class PseudonymizeUnsupportedError(UnsupportedDocumentError):
    """Solo se seudonimizan Word, Markdown y texto."""


class JsonInvalidoError(FileValidationError):
    """Un JSON que no cumple la norma (RFC 8259): dice la linea y la columna."""

    def __init__(self, mensaje: str, linea: int, columna: int) -> None:
        super().__init__(mensaje)
        self.datos = {"line": linea, "column": columna}


class JsonDemasiadoProfundoError(FileValidationError):
    """Un JSON con mas niveles de anidamiento de los que se tratan."""

    def __init__(self, mensaje: str, limite: int) -> None:
        super().__init__(mensaje)
        self.datos = {"limit_depth": limite}


class JsonDemasiadoGrandeError(DocumentTooLargeError):
    """Un JSON con mas valores de los que se revisan de una vez (MAX_OFFICE_CELLS)."""

    def __init__(self, mensaje: str, limite: int) -> None:
        super().__init__(mensaje)
        self.datos = {"limit_values": limite}


class ContrasenaCortaError(AnonymizerError):
    """La contrasena de la tabla tiene menos caracteres de los que se piden."""


class TablaIlegibleError(AnonymizerError):
    """La tabla no se puede abrir: contrasena equivocada o fichero danado."""


# Código estable por tipo de error, para que el cliente pueda reaccionar sin
# leer el mensaje.  Los mensajes de la API son técnicos y en inglés; la frase
# que ve el usuario la elige el frontend a partir de este código, que es lo que
# permite traducir la interfaz sin tocar el backend.
_ERROR_CODES: list[tuple[type, str]] = [
    (JsonDemasiadoGrandeError, "json_too_large"),
    (JsonInvalidoError, "json_invalid"),
    (JsonDemasiadoProfundoError, "json_too_deep"),
    (OfficeTooLargeError, "office_too_large"),
    (DocumentTooLargeError, "document_too_large"),
    (TooManyPagesError, "too_many_pages"),
    (EmptyPdfError, "empty_pdf"),
    (EncryptedPdfError, "encrypted_pdf"),
    (ScannedPdfNotSupportedError, "scanned_not_supported"),
    (LegacyOfficeError, "legacy_office"),
    (PseudonymizeUnsupportedError, "pseudonymize_unsupported"),
    (ContrasenaCortaError, "password_too_short"),
    (TablaIlegibleError, "table_unreadable"),
    (OfficeMacrosError, "office_macros"),
    (FileValidationError, "invalid_file"),
    (UnsupportedDocumentError, "unsupported_document"),
    (RedactionVerificationError, "verification_failed"),
    (ProcessingTimeoutError, "processing_timeout"),
    (AnonymizerError, "processing_failed"),
]


def error_code_for(exc: BaseException) -> str:
    """Código estable del error, de la subclase más específica a la más general."""
    for error_type, code in _ERROR_CODES:
        if isinstance(exc, error_type):
            return code
    return "internal_error"
