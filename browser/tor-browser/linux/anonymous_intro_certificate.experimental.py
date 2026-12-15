"""Изолированное преобразование уже проверенного сертификата intro.

Не проверяет подпись intro, устройство, срок карточки или права страницы.
Вызывать только после проверки intro доверенным владельцем и повторной проверки
его контекста. Не подключено к TLS или продукту.
"""
import base64
import hashlib
import re
import ssl
from cryptography import x509
from cryptography.hazmat.primitives import serialization


def certificate_material(encoded):
    """Возвращает точный DER, PEM и два различных SHA-256 отпечатка.

    Intro подписывает хеш ASCII base64url-строки; pin сравнивает сами DER
    с `getpeercert(binary_form=True)`. Сертификат должен быть ровно одним
    каноническим X.509 DER, без добавленных байтов и постороннего PEM.
    """
    if not isinstance(encoded,str) or len(encoded)>10923 or not re.fullmatch(r'[A-Za-z0-9_-]+',encoded):
        raise ValueError('Некорректный сертификат')
    try:
        raw=base64.b64decode(encoded+'='*((-len(encoded))%4),altchars=b'-_',validate=True)
        if not 128<=len(raw)<=8192 or base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')!=encoded:
            raise ValueError()
        cert=x509.load_der_x509_certificate(raw)
        if cert.public_bytes(serialization.Encoding.DER)!=raw:raise ValueError()
        pem=ssl.DER_cert_to_PEM_cert(raw)
        if ssl.PEM_cert_to_DER_cert(pem)!=raw:raise ValueError()
        return {'der':raw,'pem':pem,'intro_digest':hashlib.sha256(encoded.encode('ascii')).hexdigest(),
                'der_sha256':hashlib.sha256(raw).hexdigest()}
    except (ValueError,TypeError):raise ValueError('Некорректный сертификат') from None
