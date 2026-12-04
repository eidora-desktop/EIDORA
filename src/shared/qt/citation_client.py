"""One deferred citation refresh per application session."""
from PySide6 import QtCore, QtNetwork

from shared.methods_report import CITATION_URL, MAX_CITATION_BYTES, citation_cache_path, parse_eidora_citation
from shared.persistence.atomic_write import write_text_atomic


class CitationClient(QtNetwork.QNetworkAccessManager):
    updated = QtCore.Signal()

    @classmethod
    def for_session(cls):
        app = QtCore.QCoreApplication.instance()
        client = app.findChild(cls, "eidora_citation_client")
        if client is None:
            client = cls(app)
            client.setObjectName("eidora_citation_client")
        return client

    def check(self) -> None:
        if self.property("checked"):
            return
        self.setProperty("checked", True)
        request = QtNetwork.QNetworkRequest(QtCore.QUrl(CITATION_URL))
        request.setAttribute(QtNetwork.QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QtNetwork.QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        reply = self.get(request)
        reply.setReadBufferSize(MAX_CITATION_BYTES + 1)
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > MAX_CITATION_BYTES else None)
        reply.finished.connect(lambda: self._finished(reply))
        QtCore.QTimer.singleShot(5000, reply, reply.abort)

    def _finished(self, reply) -> None:
        try:
            content = bytes(reply.readAll())
            if reply.error() == QtNetwork.QNetworkReply.NetworkError.NoError and parse_eidora_citation(content):
                path = citation_cache_path()
                text = content.decode("utf-8").replace("\r\n", "\n")
                if not path.is_file() or path.read_text(encoding="utf-8") != text:
                    write_text_atomic(path, text)
                    self.updated.emit()
        except (OSError, ValueError):
            pass  # Keep the existing local citation if the update cannot be saved.
        finally:
            reply.deleteLater()
