from botocore.exceptions import BotoCoreError, ClientError
from django.http import HttpResponse
from django.utils.deprecation import MiddlewareMixin
from storages.backends.s3 import S3Storage


class PhotoStorageError(OSError):
    """A storage outage, without a credential-bearing provider error message."""


class PrivatePhotoStorage(S3Storage):
    def _save(self, name, content):
        try:
            return super()._save(name, content)
        except (BotoCoreError, ClientError):
            raise PhotoStorageError('Photo storage is temporarily unavailable.') from None

    def _open(self, name, mode='rb'):
        remote_file = None
        try:
            remote_file = super()._open(name, mode)
            # Download before returning: FileResponse otherwise triggers lazy
            # network reads outside this error boundary.
            remote_file.file
            return remote_file
        except (BotoCoreError, ClientError):
            if remote_file is not None:
                remote_file.close()
            raise PhotoStorageError('Photo storage is temporarily unavailable.') from None

    def url(self, name, *args, **kwargs):
        raise NotImplementedError('Use the authenticated photo route, not a direct media URL.')

    def exists(self, name):
        try:
            return super().exists(name)
        except (BotoCoreError, ClientError):
            raise PhotoStorageError('Photo storage is temporarily unavailable.') from None

    def delete(self, name):
        try:
            return super().delete(name)
        except (BotoCoreError, ClientError):
            raise PhotoStorageError('Photo storage is temporarily unavailable.') from None


class PhotoStorageErrorMiddleware(MiddlewareMixin):
    def process_exception(self, request, exception):
        if isinstance(exception, PhotoStorageError):
            response = HttpResponse('Photo storage is temporarily unavailable. Please try again.',
                                    status=503, content_type='text/plain')
            response['Cache-Control'] = 'private, no-store'
            return response
