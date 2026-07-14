import re
import time
import requests
import shutil
import hashlib
import zipfile
from pathlib import Path
from urllib.parse import urlparse, unquote


_BOOK_FORMATS = ('epub', 'pdf', 'mobi', 'azw', 'azw3', 'djvu', 'fb2', 'cbz', 'cbr', 'txt', 'rtf')


def _normalize_filename(raw_name, download_url):
    """Return a useful filename and whether its extension was only a guess."""
    from stacks.constants import LEGAL_FILES

    cleaned = re.sub(r'[<>:"/\\|?*]', '_', raw_name).strip().rstrip('.')
    suffix = Path(cleaned).suffix.lower()
    if suffix in LEGAL_FILES:
        return cleaned, False

    # Catalog titles often end in human format labels, for example
    # ``Title (v5.0) (epub)``. Treat the final label as the format without
    # misreading the decimal version as a filename extension.
    marker = re.search(rf'(?i)(?:[.\s_-]|\(|\[)({"|".join(_BOOK_FORMATS)})(?:\)|\])?\s*$', cleaned)
    if marker:
        extension = f".{marker.group(1).lower()}"
        base = cleaned[:marker.start()].rstrip(' ._-')
        return f"{base}{extension}", False

    url_suffix = Path(unquote(urlparse(download_url).path)).suffix.lower()
    if url_suffix in LEGAL_FILES:
        return f"{cleaned}{url_suffix}", False

    return f"{cleaned}.epub", True


def _detect_file_extension(filepath):
    """Infer common book formats from file signatures after transfer."""
    try:
        with open(filepath, 'rb') as stream:
            sample = stream.read(128)
        if sample.startswith(b'%PDF-'):
            return '.pdf'
        if sample.startswith(b'AT&TFORM') and b'DJV' in sample:
            return '.djvu'
        if len(sample) >= 68 and sample[60:68] == b'BOOKMOBI':
            return '.mobi'
        if sample.startswith(b'Rar!'):
            return '.cbr'
        if sample.startswith(b'PK\x03\x04'):
            try:
                with zipfile.ZipFile(filepath) as archive:
                    if 'mimetype' in archive.namelist() and archive.read('mimetype').strip() == b'application/epub+zip':
                        return '.epub'
            except (OSError, zipfile.BadZipFile, KeyError):
                pass
            return '.zip'
        if b'<FictionBook' in sample or b'<fictionbook' in sample.lower():
            return '.fb2'
    except OSError:
        pass
    return None

def calculate_md5(filepath):
    """Calculate MD5 hash of a file."""
    hash_md5 = hashlib.md5()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            hash_md5.update(chunk)
    return hash_md5.hexdigest()

def _looks_like_error_payload(filepath):
    """Reject small browser/error documents before tolerating a hash mismatch."""
    try:
        size = filepath.stat().st_size
        with open(filepath, "rb") as stream:
            sample = stream.read(8192).lstrip().lower()
        page_markers = (
            b"<!doctype html", b"<html", b"<head", b"<title>access denied",
            b"ddos-guard", b"cf-chl-", b"checking your browser",
        )
        return size < 1024 or any(marker in sample for marker in page_markers)
    except OSError:
        return True


def adopt_browser_download(d, source_path, download_url, title=None, md5=None, subfolder=None, allow_md5_mismatch=False):
    """Validate and publish a file transferred inside a protected browser session."""
    source_path = Path(source_path)
    if not source_path.is_file() or _looks_like_error_payload(source_path):
        source_path.unlink(missing_ok=True)
        return None
    raw_name = title or unquote(Path(urlparse(download_url).path).name) or "download.epub"
    filename, extension_was_guessed = _normalize_filename(raw_name, download_url)
    output_dir = d.output_dir / subfolder.lstrip('/') if subfolder else d.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path = d.get_unique_filename(output_dir / filename)
    if md5:
        if hasattr(d, 'status_callback'):
            d.status_callback("Verifying MD5 checksum...")
        file_md5 = calculate_md5(source_path)
        d.last_actual_md5 = file_md5.lower()
        d.last_checksum_match = file_md5.lower() == md5.lower()
        if not d.last_checksum_match and not allow_md5_mismatch:
            source_path.unlink(missing_ok=True)
            return None
        if not d.last_checksum_match:
            d.logger.warning(
                "Browser copy differs from requested MD5; keeping it for fast access (expected %s, got %s)",
                md5, file_md5,
            )
    if extension_was_guessed:
        detected_extension = _detect_file_extension(source_path)
        if detected_extension and final_path.suffix.lower() != detected_extension:
            final_path = d.get_unique_filename(final_path.with_suffix(detected_extension))
    shutil.move(str(source_path), str(final_path))
    d.logger.info("Downloaded through protected browser session: %s", final_path.name)
    return final_path


def download_direct(d, download_url, title=None, total_size=None, supports_resume=True, resume_attempts=3, md5=None, subfolder=None, allow_md5_mismatch=False):
    """Download a file directly from a URL with resume support.

    Args:
        d: Downloader instance
        download_url: URL to download from
        title: Expected filename
        total_size: Expected file size (optional)
        supports_resume: Whether resume is supported
        resume_attempts: Number of resume attempts
        md5: Expected MD5 hash for verification (optional)
        subfolder: Subfolder path to save file to (optional)
    """
    try:
        # Determine filename
        if not title:
            d.logger.warning("No title provided, extracting from URL")
            parsed_url = urlparse(download_url)
            filename = unquote(Path(parsed_url.path).name)
            if not filename:
                filename = 'download.epub'  # Default fallback
        else:
            filename = title

        original_filename = filename
        filename, extension_was_guessed = _normalize_filename(filename, download_url)
        if filename != original_filename:
            d.logger.info("Assigned file extension from title, URL, or format fallback: %s", filename)
        
        # Get unique path (with subfolder if specified)
        if subfolder:
            # Create subfolder if it doesn't exist
            output_dir = d.output_dir / subfolder.lstrip('/')
            output_dir.mkdir(parents=True, exist_ok=True)
            base_final_path = output_dir / filename
        else:
            base_final_path = d.output_dir / filename
        final_path = d.get_unique_filename(base_final_path)
        temp_path = d.incomplete_dir / f"{final_path.name}.part"
        
        # Check for partial download
        downloaded = 0
        if temp_path.exists() and supports_resume:
            downloaded = temp_path.stat().st_size
            d.logger.info(f"Found partial file: {downloaded}/{total_size if total_size else '?'} bytes")
        
        # Download with resume
        for attempt in range(resume_attempts):
            try:
                headers = {}
                if downloaded > 0 and supports_resume:
                    headers['Range'] = f'bytes={downloaded}-'
                    d.logger.info(f"Resuming from byte {downloaded}")

                response = d.session.get(download_url, headers=headers, stream=True, timeout=(8, 30))

                if downloaded > 0 and response.status_code not in [200, 206]:
                    d.logger.warning(f"Resume not supported (status {response.status_code}), starting fresh")
                    downloaded = 0
                    temp_path.unlink(missing_ok=True)
                    response = d.session.get(download_url, stream=True, timeout=(8, 30))

                # Get total size
                if total_size is None:
                    content_length = response.headers.get('Content-Length')
                    if content_length:
                        if response.status_code == 206:
                            total_size = downloaded + int(content_length)
                        else:
                            total_size = int(content_length)
                
                # Download
                mode = 'ab' if downloaded > 0 else 'wb'

                # Track speed
                start_time = time.time()
                last_update_time = start_time
                last_downloaded = downloaded
                speed_samples = []  # Keep last few samples for smoothing

                with open(temp_path, mode) as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)

                            # Always call progress_callback every 0.5 s so heartbeats and
                            # cancellation work even when Content-Length is not known.
                            if d.progress_callback:
                                current_time = time.time()
                                time_diff = current_time - last_update_time

                                if time_diff >= 0.5:
                                    bytes_diff = downloaded - last_downloaded
                                    current_speed = bytes_diff / time_diff

                                    speed_samples.append(current_speed)
                                    if len(speed_samples) > 5:
                                        speed_samples.pop(0)

                                    avg_speed = sum(speed_samples) / len(speed_samples)

                                    # Some mirrors report an inaccurate Content-Length (most
                                    # commonly after transparent compression or proxying). Keep
                                    # the UI stable while the MD5 verification remains the source
                                    # of truth for accepting the completed payload.
                                    percent = round(min(downloaded / total_size, 1) * 100, 1) if total_size else 0
                                    should_continue = d.progress_callback({
                                        'total_size': total_size,
                                        'downloaded': downloaded,
                                        'percent': percent,
                                        'speed': int(avg_speed)
                                    })

                                    # Check if callback returned False (cancel signal)
                                    if should_continue is False:
                                        if hasattr(d, 'status_callback'):
                                            d.status_callback("Stopping download...")
                                        return None

                                    last_update_time = current_time
                                    last_downloaded = downloaded
                
                # Verify complete
                if total_size and downloaded < total_size:
                    raise Exception(f"Incomplete download: {downloaded}/{total_size} bytes")

                # Verify MD5 hash if provided
                if md5:
                    if hasattr(d, 'status_callback'):
                        d.status_callback("Verifying MD5 checksum...")
                    d.logger.info("Verifying MD5 checksum...")
                    file_md5 = calculate_md5(temp_path)
                    d.last_actual_md5 = file_md5.lower()
                    d.last_checksum_match = file_md5.lower() == md5.lower()
                    if not d.last_checksum_match:
                        plausible_fast_copy = allow_md5_mismatch and not _looks_like_error_payload(temp_path)
                        if plausible_fast_copy:
                            d.logger.warning("Direct copy differs from requested MD5; keeping it for fast access (expected %s, got %s)", md5, file_md5)
                            d.logger.warning("Keeping plausible direct-mirror file for fast access; exact replacement remains optional")
                            if hasattr(d, 'status_callback'):
                                d.status_callback("Fast copy downloaded; exact MD5 copy is optional")
                        else:
                            if allow_md5_mismatch:
                                d.logger.warning("Direct mirror returned a non-book response; skipping")
                                d.logger.debug("Rejected response checksum: expected %s, got %s", md5, file_md5)
                            else:
                                d.logger.error(f"MD5 mismatch: expected {md5}, got {file_md5}")
                            if hasattr(d, 'status_callback'):
                                d.status_callback("MD5 verification failed - trying another route")
                            temp_path.unlink(missing_ok=True)
                            return None
                    else:
                        d.logger.info("MD5 checksum verified")

                if extension_was_guessed:
                    detected_extension = _detect_file_extension(temp_path)
                    if detected_extension and final_path.suffix.lower() != detected_extension:
                        final_path = d.get_unique_filename(final_path.with_suffix(detected_extension))
                        d.logger.info("Detected file format and assigned %s extension", detected_extension)

                # Move to final location
                final_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(temp_path), str(final_path))

                d.logger.info(f"Downloaded: {final_path.name}")
                return final_path
                
            except requests.exceptions.ChunkedEncodingError:
                if attempt < resume_attempts - 1 and supports_resume:
                    d.logger.warning(f"Connection interrupted, resuming (attempt {attempt + 1}/{resume_attempts})")
                    time.sleep(2 ** attempt)
                    continue
                else:
                    return None
                    
            except Exception as e:
                d.logger.error(f"Download error: {e}")
                if attempt < resume_attempts - 1 and supports_resume:
                    time.sleep(2 ** attempt)
                    continue
                return None
        
        return None
        
    except Exception as e:
        d.logger.error(f"Fatal download error: {e}")
        return None
