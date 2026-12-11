#!/usr/bin/env python3
"""
png2cube.py

Convert a HALD PNG LUT into an Adobe-style .cube 3D LUT file.

License: MIT (see LICENSE).

Upgraded for elementary-coder: descriptive names + required comments added;
overall structure and ordering taken from the supplied skeleton. This build
adds 16-bit PNG loading (Pillow reduces 16-bit RGB to 8-bit), optional
trilinear resize of LUT_3D_SIZE, and directory batch conversion.

Single file:
  python3 png2cube.py input.png output.cube [--title TITLE] [--size SIZE]

Batch (every .png in a directory):
  python3 png2cube.py -d input_directory [-o output_directory] [--size SIZE]
"""

# Standard library imports
import argparse
import logging
import os
import queue
import struct
import sys
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import StringIO
from pathlib import Path
from typing import List, Optional, Tuple

# Third-party imports
import numpy


# =============================================================================
# CONFIGURATION - Customizable variables and switches (grouped by category)
# =============================================================================

# --- LUT geometry ---
# Smallest LUT_3D_SIZE this tool will write. Size 1 is legal in the spec
# but is not useful as a color lookup table.
minimum_lut_three_dimension_size = 2
# Safety cap so a misread PNG cannot ask for a 1000^3 table.
maximum_lut_three_dimension_size = 256
# HALD image edge (pixels) above this is rejected before inflate.
maximum_hald_image_edge_pixels = 4096

# --- .cube text ---
# 16-bit PNG steps are about 1/65535 ≈ 0.000015, so 8 decimals keep them.
cube_sample_decimal_places = 8
cube_file_extension = ".cube"
default_cube_title_when_missing = "Generated LUT"
png_input_file_extension = ".png"

# --- PNG decode ---
png_signature_bytes = b"\x89PNG\r\n\x1a\n"
png_color_type_truecolor = 2
png_color_type_truecolor_with_alpha = 6
png_filter_none = 0
png_filter_sub = 1
png_filter_up = 2
png_filter_average = 3
png_filter_paeth = 4
png_supported_bit_depths = (8, 16)

# --- Threads ---
# 0 means "use os.cpu_count()". Conversion is mostly Python so extra
# threads mainly overlap zlib inflate and file writes.
conversion_worker_thread_count = 0

# --- Debug / verbose (no remote calls in this tool) ---
debug_verbose_logging_enabled = 0  # 1 = extra decode/size logs


# =============================================================================
# LOGGER AND ERROR HANDLER
# =============================================================================

logging.basicConfig(level=logging.INFO, format="%(message)s")

log_shutdown_sentinel = object()
log_message_queue: queue.Queue = queue.Queue()


class CubeConversionError(Exception):
    """Raised when one PNG cannot be turned into a .cube file."""


def log_error(message: str) -> None:
    """Post an error line to the log worker."""
    log_message_queue.put(("error", message))


def log_info(message: str) -> None:
    """Post an info line to the log worker."""
    log_message_queue.put(("info", message))


def log_warning(message: str) -> None:
    """Post a warning line to the log worker."""
    log_message_queue.put(("warning", message))


def log_worker() -> None:
    """
    Drain the log queue onto stderr through the logging module.

    Stops when it receives log_shutdown_sentinel.
    """
    while True:
        payload = log_message_queue.get()
        if payload is log_shutdown_sentinel:
            log_message_queue.task_done()
            break
        else:
            level_name, message = payload
            if level_name == "error":
                logging.error(message)
            else:
                if level_name == "warning":
                    logging.warning(message)
                else:
                    logging.info(message)
            log_message_queue.task_done()


log_thread = threading.Thread(target=log_worker, name="png2cube-log", daemon=True)
log_thread.start()


# =============================================================================
# LOCAL DATA SECTION
# =============================================================================

# File I/O jobs go through this queue. The worker is the only place that
# calls open(), Path.iterdir(), or Path.mkdir() for conversion files.
file_io_shutdown_sentinel = object()
file_io_job_queue: queue.Queue = queue.Queue()


# =============================================================================
# ENTRY POINT
# =============================================================================

def main() -> None:
    """
    Parse the command line, start the file I/O worker, and convert either
    one HALD PNG or every PNG in a directory.

    Side effects: reads PNG files, writes .cube files, starts and joins
    the file I/O thread. Process exit code is 0 on full success and 1
    when any conversion fails.
    """
    argument_parser = argparse.ArgumentParser(
        description=(
            "Convert a HALD PNG LUT to a .cube LUT file. "
            "Supports 8-bit and 16-bit PNG, optional LUT size, and "
            "directory batch conversion."
        )
    )
    argument_parser.add_argument(
        "modified_png",
        nargs="?",
        default=None,
        help="Color-graded HALD PNG file (single-file mode)",
    )
    argument_parser.add_argument(
        "output_cube",
        nargs="?",
        default=None,
        help="Output .cube file path (single-file mode)",
    )
    argument_parser.add_argument(
        "-d",
        "--directory",
        dest="input_directory",
        default=None,
        help="Directory of HALD PNG files to convert in batch",
    )
    argument_parser.add_argument(
        "-o",
        "--output-directory",
        dest="output_directory",
        default=None,
        help="Directory for .cube files in batch mode (default: next to each PNG)",
    )
    argument_parser.add_argument(
        "--title",
        default=None,
        help=(
            "TITLE line for single-file mode (default: input PNG file name "
            "without the extension)"
        ),
    )
    argument_parser.add_argument(
        "-s",
        "--size",
        dest="output_lut_three_dimension_size",
        type=int,
        default=None,
        help=(
            "Output LUT_3D_SIZE (for example 33). Must be at least 2 and "
            "no larger than the PNG native size. Default: native size."
        ),
    )
    parsed_arguments = argument_parser.parse_args()

    file_io_thread = threading.Thread(
        target=file_io_worker_loop,
        name="png2cube-file-io",
        daemon=False,
    )
    file_io_thread.start()
    process_exit_code = 0
    try:
        input_directory = parsed_arguments.input_directory
        output_directory = parsed_arguments.output_directory
        output_lut_three_dimension_size = (
            parsed_arguments.output_lut_three_dimension_size
        )
        if input_directory is not None:
            if parsed_arguments.modified_png is not None:
                log_error(
                    "Do not pass a single PNG path together with "
                    "-d/--directory."
                )
                process_exit_code = 1
            else:
                if parsed_arguments.title is not None:
                    log_warning(
                        "--title is ignored in directory mode; each .cube "
                        "TITLE uses the PNG file name."
                    )
                else:
                    pass
                try:
                    failed_file_count = batch_convert_directory(
                        input_directory=input_directory,
                        output_directory=output_directory,
                        output_lut_three_dimension_size=(
                            output_lut_three_dimension_size
                        ),
                    )
                    if failed_file_count > 0:
                        process_exit_code = 1
                    else:
                        pass
                except CubeConversionError as conversion_error:
                    log_error(str(conversion_error))
                    process_exit_code = 1
        else:
            if parsed_arguments.modified_png is None:
                log_error(
                    "Provide a PNG path and a .cube path, or use "
                    "-d/--directory."
                )
                process_exit_code = 1
            else:
                if parsed_arguments.output_cube is None:
                    log_error(
                        "Single-file mode needs both the PNG path and the "
                        ".cube path."
                    )
                    process_exit_code = 1
                else:
                    if output_directory is not None:
                        log_error(
                            "-o/--output-directory is only used with "
                            "-d/--directory."
                        )
                        process_exit_code = 1
                    else:
                        input_hald_png_path = parsed_arguments.modified_png
                        output_cube_file_path = parsed_arguments.output_cube
                        cube_title = parsed_arguments.title
                        if cube_title is None:
                            # Default TITLE is the original HALD file name,
                            # not the .cube output name.
                            cube_title = Path(input_hald_png_path).stem
                        else:
                            pass
                        try:
                            cube_convert_hald_png_file(
                                input_hald_png_path=input_hald_png_path,
                                output_cube_file_path=output_cube_file_path,
                                cube_title=cube_title,
                                output_lut_three_dimension_size=(
                                    output_lut_three_dimension_size
                                ),
                            )
                        except CubeConversionError as conversion_error:
                            log_error(str(conversion_error))
                            process_exit_code = 1
    finally:
        file_io_shutdown_worker()
        file_io_thread.join()
        log_message_queue.put(log_shutdown_sentinel)
        log_thread.join(timeout=5)

    sys.exit(process_exit_code)


# =============================================================================
# FILE I/O QUEUE
# =============================================================================

def file_io_await_job(
    operation_name: str,
    file_path: Optional[str],
    text_payload: Optional[str],
) -> Tuple[str, object]:
    """
    Put one job on the file I/O queue and wait for the worker.

    operation_name is "read_bytes", "write_text", "list_png",
    "create_directory", or "shutdown". file_path is the target path.
    text_payload is the UTF-8 text to write, or None.

    Returns (outcome_kind, outcome_value) where outcome_kind is "ok" or
    "error".
    """
    result_holder: queue.Queue = queue.Queue()
    file_io_job_queue.put(
        (operation_name, file_path, text_payload, result_holder)
    )
    outcome_kind, outcome_value = result_holder.get()
    return (outcome_kind, outcome_value)  # worker result pair


def file_io_create_directory(file_path: str) -> None:
    """
    Create a directory and parents through the I/O worker.

    file_path is the directory to create. Raises CubeConversionError if
    mkdir fails.
    """
    outcome_kind, outcome_value = file_io_await_job(
        "create_directory",
        file_path,
        None,
    )
    if outcome_kind != "ok":
        raise CubeConversionError(str(outcome_value))
    else:
        return  # directory now exists


def file_io_list_png_file_names(file_path: str) -> List[str]:
    """
    List .png file names (not subfolders) in file_path.

    Returns a sorted list of file names only (no directory prefix).
    Raises CubeConversionError if the directory cannot be read.
    """
    outcome_kind, outcome_value = file_io_await_job(
        "list_png",
        file_path,
        None,
    )
    if outcome_kind != "ok":
        raise CubeConversionError(str(outcome_value))
    else:
        return outcome_value  # sorted PNG file names in the directory


def file_io_read_bytes(file_path: str) -> bytes:
    """
    Read a whole file as bytes through the I/O worker.

    Returns the file contents. Raises CubeConversionError on failure.
    """
    outcome_kind, outcome_value = file_io_await_job(
        "read_bytes",
        file_path,
        None,
    )
    if outcome_kind != "ok":
        raise CubeConversionError(str(outcome_value))
    else:
        return outcome_value  # raw file bytes


def file_io_shutdown_worker() -> None:
    """Ask the file I/O worker to stop after jobs already on the queue."""
    file_io_job_queue.put(
        ("shutdown", None, None, None)
    )
    return  # sentinel posted


def file_io_worker_loop() -> None:
    """
    Background thread: the only conversion path that touches the disk.

    Handles read_bytes, write_text, list_png, create_directory, and
    shutdown. Each job's result_holder gets ("ok", value) or
    ("error", message).
    """
    while True:
        job = file_io_job_queue.get()
        operation_name, file_path, text_payload, result_holder = job
        if operation_name == "shutdown":
            file_io_job_queue.task_done()
            break
        else:
            try:
                if operation_name == "read_bytes":
                    with open(file_path, "rb") as input_file:
                        file_bytes = input_file.read()
                    result_holder.put(("ok", file_bytes))
                else:
                    if operation_name == "write_text":
                        with open(
                            file_path,
                            "w",
                            encoding="utf-8",
                            newline="\n",
                        ) as output_file:
                            output_file.write(text_payload)
                        result_holder.put(("ok", None))
                    else:
                        if operation_name == "list_png":
                            directory_path = Path(file_path)
                            png_file_names: List[str] = []
                            for directory_entry in directory_path.iterdir():
                                if directory_entry.is_file():
                                    if (
                                        directory_entry.suffix.lower()
                                        == png_input_file_extension
                                    ):
                                        png_file_names.append(
                                            directory_entry.name
                                        )
                                    else:
                                        pass
                                else:
                                    pass
                            png_file_names.sort()
                            result_holder.put(("ok", png_file_names))
                        else:
                            if operation_name == "create_directory":
                                Path(file_path).mkdir(
                                    parents=True,
                                    exist_ok=True,
                                )
                                result_holder.put(("ok", None))
                            else:
                                result_holder.put(
                                    (
                                        "error",
                                        "Unknown file I/O operation: "
                                        + operation_name,
                                    )
                                )
            except Exception as file_io_error:
                if result_holder is not None:
                    result_holder.put(("error", str(file_io_error)))
                else:
                    pass
            file_io_job_queue.task_done()
    return  # worker thread exit


def file_io_write_text(file_path: str, text_payload: str) -> None:
    """
    Write UTF-8 text through the I/O worker, replacing any file
    already at file_path.

    Raises CubeConversionError on failure.
    """
    outcome_kind, outcome_value = file_io_await_job(
        "write_text",
        file_path,
        text_payload,
    )
    if outcome_kind != "ok":
        raise CubeConversionError(str(outcome_value))
    else:
        return  # text written


# =============================================================================
# PNG DECODE (8-bit and 16-bit RGB / RGBA, non-interlaced)
# =============================================================================

def png_chunk_parse_all(png_file_bytes: bytes) -> Tuple[
    int,
    int,
    int,
    int,
    int,
    bytes,
]:
    """
    Walk PNG chunks and return IHDR fields plus concatenated IDAT bytes.

    png_file_bytes is the whole file. Returns
    (image_width, image_height, bit_depth, color_type, interlace_method,
    concatenated_idat_bytes). Raises CubeConversionError when the file
    is not a supported PNG.
    """
    if png_file_bytes[:8] != png_signature_bytes:
        raise CubeConversionError(
            "File is not a PNG (signature mismatch)."
        )
    else:
        pass

    byte_offset = 8
    image_width = None
    image_height = None
    bit_depth = None
    color_type = None
    interlace_method = None
    idat_parts: List[bytes] = []
    found_iend_chunk = False

    while byte_offset + 8 <= len(png_file_bytes):
        chunk_length, chunk_type = struct.unpack(
            ">I4s",
            png_file_bytes[byte_offset : byte_offset + 8],
        )
        chunk_start = byte_offset + 8
        chunk_end = chunk_start + chunk_length
        if chunk_end + 4 > len(png_file_bytes):
            raise CubeConversionError("PNG file is truncated.")
        else:
            chunk_payload = png_file_bytes[chunk_start:chunk_end]
            chunk_crc_expected = struct.unpack(
                ">I",
                png_file_bytes[chunk_end : chunk_end + 4],
            )[0]
            chunk_crc_actual = zlib.crc32(chunk_type + chunk_payload) & 0xFFFFFFFF
            if chunk_crc_actual != chunk_crc_expected:
                raise CubeConversionError(
                    "PNG chunk CRC mismatch on "
                    + chunk_type.decode("latin-1", errors="replace")
                    + "."
                )
            else:
                if chunk_type == b"IHDR":
                    if chunk_length != 13:
                        raise CubeConversionError("PNG IHDR length is not 13.")
                    else:
                        (
                            image_width,
                            image_height,
                            bit_depth,
                            color_type,
                            compression_method,
                            filter_method,
                            interlace_method,
                        ) = struct.unpack(">IIBBBBB", chunk_payload)
                        if compression_method != 0:
                            raise CubeConversionError(
                                "PNG compression method is not 0."
                            )
                        else:
                            if filter_method != 0:
                                raise CubeConversionError(
                                    "PNG filter method is not 0."
                                )
                            else:
                                pass
                else:
                    if chunk_type == b"IDAT":
                        idat_parts.append(chunk_payload)
                    else:
                        if chunk_type == b"IEND":
                            found_iend_chunk = True
                            break
                        else:
                            pass
            byte_offset = chunk_end + 4

    if image_width is None:
        raise CubeConversionError("PNG has no IHDR chunk.")
    else:
        if not found_iend_chunk:
            raise CubeConversionError("PNG has no IEND chunk.")
        else:
            if len(idat_parts) == 0:
                raise CubeConversionError("PNG has no IDAT image data.")
            else:
                concatenated_idat_bytes = b"".join(idat_parts)
                return (
                    image_width,
                    image_height,
                    bit_depth,
                    color_type,
                    interlace_method,
                    concatenated_idat_bytes,
                )  # IHDR fields plus raw compressed pixels


def png_filter_paeth_predictor(
    left_byte: int,
    upper_byte: int,
    upper_left_byte: int,
) -> int:
    """
    PNG Paeth predictor: choose the neighbor closest to
    left + upper - upper_left.

    Returns one of left_byte, upper_byte, or upper_left_byte.
    """
    predicted_value = left_byte + upper_byte - upper_left_byte
    distance_left = abs(predicted_value - left_byte)
    distance_upper = abs(predicted_value - upper_byte)
    distance_upper_left = abs(predicted_value - upper_left_byte)
    if distance_left <= distance_upper:
        if distance_left <= distance_upper_left:
            return left_byte  # left neighbor is the closest
        else:
            return upper_left_byte  # upper-left neighbor is the closest
    else:
        if distance_upper <= distance_upper_left:
            return upper_byte  # upper neighbor is the closest
        else:
            return upper_left_byte  # upper-left neighbor is the closest


def png_filter_reconstruct_scanlines(
    decompressed_bytes: bytes,
    image_width: int,
    image_height: int,
    bytes_per_pixel: int,
) -> bytes:
    """
    Undo PNG per-scanline filters (None, Sub, Up, Average, Paeth).

    Filters run on bytes, including 16-bit samples. Returns a packed
    RGB(A) buffer with no filter bytes. Raises CubeConversionError on
    an unknown filter type or a length mismatch.
    """
    scanline_stride = image_width * bytes_per_pixel
    expected_length = image_height * (1 + scanline_stride)
    if len(decompressed_bytes) != expected_length:
        raise CubeConversionError(
            "PNG inflated size does not match width, height, and bit depth."
        )
    else:
        reconstructed_bytes = bytearray(image_height * scanline_stride)
        previous_scanline = bytearray(scanline_stride)
        source_offset = 0
        destination_offset = 0
        for scanline_index in range(image_height):
            filter_type = decompressed_bytes[source_offset]
            source_offset += 1
            encoded_scanline = decompressed_bytes[
                source_offset : source_offset + scanline_stride
            ]
            source_offset += scanline_stride
            reconstructed_scanline = bytearray(scanline_stride)
            if filter_type == png_filter_none:
                reconstructed_scanline[:] = encoded_scanline
            else:
                if filter_type == png_filter_sub:
                    for byte_index in range(scanline_stride):
                        if byte_index >= bytes_per_pixel:
                            left_byte = reconstructed_scanline[
                                byte_index - bytes_per_pixel
                            ]
                        else:
                            left_byte = 0
                        reconstructed_scanline[byte_index] = (
                            encoded_scanline[byte_index] + left_byte
                        ) & 255
                else:
                    if filter_type == png_filter_up:
                        for byte_index in range(scanline_stride):
                            reconstructed_scanline[byte_index] = (
                                encoded_scanline[byte_index]
                                + previous_scanline[byte_index]
                            ) & 255
                    else:
                        if filter_type == png_filter_average:
                            for byte_index in range(scanline_stride):
                                if byte_index >= bytes_per_pixel:
                                    left_byte = reconstructed_scanline[
                                        byte_index - bytes_per_pixel
                                    ]
                                else:
                                    left_byte = 0
                                upper_byte = previous_scanline[byte_index]
                                reconstructed_scanline[byte_index] = (
                                    encoded_scanline[byte_index]
                                    + ((left_byte + upper_byte) // 2)
                                ) & 255
                        else:
                            if filter_type == png_filter_paeth:
                                for byte_index in range(scanline_stride):
                                    if byte_index >= bytes_per_pixel:
                                        left_byte = reconstructed_scanline[
                                            byte_index - bytes_per_pixel
                                        ]
                                        upper_left_byte = previous_scanline[
                                            byte_index - bytes_per_pixel
                                        ]
                                    else:
                                        left_byte = 0
                                        upper_left_byte = 0
                                    upper_byte = previous_scanline[byte_index]
                                    predicted_byte = png_filter_paeth_predictor(
                                        left_byte,
                                        upper_byte,
                                        upper_left_byte,
                                    )
                                    reconstructed_scanline[byte_index] = (
                                        encoded_scanline[byte_index]
                                        + predicted_byte
                                    ) & 255
                            else:
                                raise CubeConversionError(
                                    "PNG scanline uses unknown filter type "
                                    + str(filter_type)
                                    + "."
                                )
            reconstructed_bytes[
                destination_offset : destination_offset + scanline_stride
            ] = reconstructed_scanline
            previous_scanline = reconstructed_scanline
            destination_offset += scanline_stride
        return bytes(reconstructed_bytes)  # packed pixels without filter bytes


def png_image_decode_from_bytes(png_file_bytes: bytes) -> Tuple[
    numpy.ndarray,
    int,
    int,
    int,
]:
    """
    Decode a non-interlaced 8-bit or 16-bit RGB/RGBA PNG.

    Returns (pixel_array, bit_depth, image_width, image_height).
    pixel_array is shape (height, width, 3) as uint8 or uint16.
    Alpha is dropped. Interlaced, paletted, and other color types are
    rejected.
    """
    (
        image_width,
        image_height,
        bit_depth,
        color_type,
        interlace_method,
        concatenated_idat_bytes,
    ) = png_chunk_parse_all(png_file_bytes)

    if image_width < 1:
        raise CubeConversionError("PNG width is less than 1.")
    else:
        if image_height < 1:
            raise CubeConversionError("PNG height is less than 1.")
        else:
            if image_width > maximum_hald_image_edge_pixels:
                raise CubeConversionError(
                    "PNG width "
                    + str(image_width)
                    + " is above the safety cap of "
                    + str(maximum_hald_image_edge_pixels)
                    + " pixels."
                )
            else:
                if image_height > maximum_hald_image_edge_pixels:
                    raise CubeConversionError(
                        "PNG height "
                        + str(image_height)
                        + " is above the safety cap of "
                        + str(maximum_hald_image_edge_pixels)
                        + " pixels."
                    )
                else:
                    pass

    if interlace_method != 0:
        raise CubeConversionError(
            "Interlaced PNG is not supported. Save the HALD as a "
            "non-interlaced PNG."
        )
    else:
        pass

    if bit_depth not in png_supported_bit_depths:
        raise CubeConversionError(
            "PNG bit depth "
            + str(bit_depth)
            + " is not 8 or 16."
        )
    else:
        pass

    if color_type == png_color_type_truecolor:
        channel_count = 3
    else:
        if color_type == png_color_type_truecolor_with_alpha:
            channel_count = 4
        else:
            raise CubeConversionError(
                "PNG color type "
                + str(color_type)
                + " is not RGB or RGBA."
            )

    bytes_per_sample = bit_depth // 8
    bytes_per_pixel = channel_count * bytes_per_sample
    expected_inflated_length = image_height * (
        1 + image_width * bytes_per_pixel
    )
    try:
        decompressed_bytes = zlib.decompress(concatenated_idat_bytes)
    except zlib.error as inflate_error:
        raise CubeConversionError(
            "PNG IDAT inflate failed: " + str(inflate_error)
        )
    if len(decompressed_bytes) != expected_inflated_length:
        raise CubeConversionError(
            "PNG inflated size does not match width, height, and bit depth."
        )
    else:
        pass

    packed_pixels = png_filter_reconstruct_scanlines(
        decompressed_bytes,
        image_width,
        image_height,
        bytes_per_pixel,
    )
    if bit_depth == 16:
        sample_array = numpy.frombuffer(packed_pixels, dtype=">u2")
    else:
        sample_array = numpy.frombuffer(packed_pixels, dtype=numpy.uint8)
    sample_array = sample_array.reshape(
        image_height,
        image_width,
        channel_count,
    )
    if channel_count == 4:
        rgb_array = numpy.array(sample_array[:, :, :3], copy=True)
    else:
        rgb_array = numpy.array(sample_array, copy=True)

    if debug_verbose_logging_enabled == 1:
        log_info(
            "Decoded PNG "
            + str(image_width)
            + "x"
            + str(image_height)
            + " "
            + str(bit_depth)
            + "-bit RGB"
        )
    else:
        pass

    return (
        rgb_array,
        bit_depth,
        image_width,
        image_height,
    )  # RGB array, bit depth, and size


# =============================================================================
# HALD GEOMETRY
# =============================================================================

def hald_native_size_from_pixel_count(pixel_count: int) -> int:
    """
    Cube-root of the pixel count, which is LUT_3D_SIZE for a HALD.

    A 512x512 HALD is 64^3 pixels. A 1728x1728 HALD is 144^3 pixels.
    Raises CubeConversionError when the count is not a perfect cube.
    """
    native_lut_three_dimension_size = int(round(pixel_count ** (1.0 / 3.0)))
    if (
        native_lut_three_dimension_size ** 3 != pixel_count
    ):
        raise CubeConversionError(
            "Image pixel count is not a perfect cube, so this is not a "
            "HALD CLUT. A 512x512 image is 64^3. A 1728x1728 image is "
            "144^3."
        )
    else:
        if native_lut_three_dimension_size < minimum_lut_three_dimension_size:
            raise CubeConversionError(
                "HALD native size "
                + str(native_lut_three_dimension_size)
                + " is below "
                + str(minimum_lut_three_dimension_size)
                + "."
            )
        else:
            if (
                native_lut_three_dimension_size
                > maximum_lut_three_dimension_size
            ):
                raise CubeConversionError(
                    "HALD native size "
                    + str(native_lut_three_dimension_size)
                    + " is above the safety cap of "
                    + str(maximum_lut_three_dimension_size)
                    + "."
                )
            else:
                return native_lut_three_dimension_size  # LUT_3D_SIZE of this HALD


def hald_validate_pixel_count(
    image_width: int,
    image_height: int,
) -> int:
    """
    Check that width*height is a valid HALD pixel count.

    Returns the native LUT_3D_SIZE. Square images are the usual case;
    any shape whose pixel count is a perfect cube is accepted, matching
    the original script.
    """
    pixel_count = image_width * image_height
    native_lut_three_dimension_size = hald_native_size_from_pixel_count(
        pixel_count
    )
    return native_lut_three_dimension_size  # native cube edge from the PNG size


# =============================================================================
# LUT RESAMPLING
# =============================================================================

def lut_reshape_flat_pixels_to_cube(
    rgb_array: numpy.ndarray,
    native_lut_three_dimension_size: int,
) -> numpy.ndarray:
    """
    Pack row-major HALD pixels into a cube indexed
    [blue_index, green_index, red_index, channel].

    rgb_array is (height, width, 3) already in 0..1 float. Returns a
    cube of shape (native, native, native, 3).
    """
    flat_pixels = rgb_array.reshape((-1, 3))
    lut_cube = flat_pixels.reshape(
        (
            native_lut_three_dimension_size,
            native_lut_three_dimension_size,
            native_lut_three_dimension_size,
            3,
        )
    )
    return lut_cube  # 3D LUT with red changing fastest in memory


def lut_resize_trilinear(
    native_lut_cube: numpy.ndarray,
    native_lut_three_dimension_size: int,
    output_lut_three_dimension_size: int,
) -> numpy.ndarray:
    """
    Resample a LUT cube to a smaller or equal LUT_3D_SIZE.

    Uses trilinear interpolation in the 3D grid. Same-size requests
    return native_lut_cube unchanged. output size must already be
    validated against native size.
    """
    if output_lut_three_dimension_size == native_lut_three_dimension_size:
        return native_lut_cube  # no resampling
    else:
        native_maximum_index = native_lut_three_dimension_size - 1
        output_maximum_index = output_lut_three_dimension_size - 1
        coordinate_scale = (
            float(native_maximum_index) / float(output_maximum_index)
        )
        output_source_coordinates = (
            numpy.arange(output_lut_three_dimension_size, dtype=numpy.float64)
            * coordinate_scale
        )
        index_floor = numpy.floor(output_source_coordinates).astype(numpy.int64)
        index_ceil = numpy.minimum(
            index_floor + 1,
            native_maximum_index,
        )
        mix_fraction = output_source_coordinates - index_floor.astype(
            numpy.float64
        )

        blue_floor, green_floor, red_floor = numpy.meshgrid(
            index_floor,
            index_floor,
            index_floor,
            indexing="ij",
        )
        blue_ceil, green_ceil, red_ceil = numpy.meshgrid(
            index_ceil,
            index_ceil,
            index_ceil,
            indexing="ij",
        )
        blue_mix, green_mix, red_mix = numpy.meshgrid(
            mix_fraction,
            mix_fraction,
            mix_fraction,
            indexing="ij",
        )

        red_mix_expanded = red_mix[..., numpy.newaxis]
        green_mix_expanded = green_mix[..., numpy.newaxis]
        blue_mix_expanded = blue_mix[..., numpy.newaxis]

        corner_000 = native_lut_cube[blue_floor, green_floor, red_floor]
        corner_001 = native_lut_cube[blue_floor, green_floor, red_ceil]
        corner_010 = native_lut_cube[blue_floor, green_ceil, red_floor]
        corner_011 = native_lut_cube[blue_floor, green_ceil, red_ceil]
        corner_100 = native_lut_cube[blue_ceil, green_floor, red_floor]
        corner_101 = native_lut_cube[blue_ceil, green_floor, red_ceil]
        corner_110 = native_lut_cube[blue_ceil, green_ceil, red_floor]
        corner_111 = native_lut_cube[blue_ceil, green_ceil, red_ceil]

        edge_00 = (
            corner_000 * (1.0 - red_mix_expanded)
            + corner_001 * red_mix_expanded
        )
        edge_01 = (
            corner_010 * (1.0 - red_mix_expanded)
            + corner_011 * red_mix_expanded
        )
        edge_10 = (
            corner_100 * (1.0 - red_mix_expanded)
            + corner_101 * red_mix_expanded
        )
        edge_11 = (
            corner_110 * (1.0 - red_mix_expanded)
            + corner_111 * red_mix_expanded
        )
        face_0 = (
            edge_00 * (1.0 - green_mix_expanded)
            + edge_01 * green_mix_expanded
        )
        face_1 = (
            edge_10 * (1.0 - green_mix_expanded)
            + edge_11 * green_mix_expanded
        )
        resampled_lut_cube = (
            face_0 * (1.0 - blue_mix_expanded)
            + face_1 * blue_mix_expanded
        )
        return resampled_lut_cube  # cube at the requested LUT_3D_SIZE


# =============================================================================
# CUBE FILE BUILD AND CONVERT
# =============================================================================

def cube_apply_title_sanitization(cube_title: str) -> str:
    """
    Make TITLE safe for a one-line .cube header.

    Strips quotes and line breaks so the header stays one TITLE line.
    """
    sanitized_title = (
        cube_title.replace('"', "'").replace("\n", " ").replace("\r", " ")
    )
    sanitized_title = sanitized_title.strip()
    if sanitized_title == "":
        return default_cube_title_when_missing  # empty title after cleaning
    else:
        return sanitized_title  # TITLE text without quotes or newlines


def cube_build_file_text(
    lut_cube: numpy.ndarray,
    output_lut_three_dimension_size: int,
    cube_title: str,
) -> str:
    """
    Build the full .cube file text (header plus RGB rows).

    lut_cube is (size, size, size, 3) in 0..1, indexed
    [blue, green, red, channel] so reshape(-1, 3) is the .cube order
    (red fastest, blue slowest).
    """
    sanitized_title = cube_apply_title_sanitization(cube_title)
    header_text = (
        'TITLE "'
        + sanitized_title
        + '"\n'
        + "LUT_3D_SIZE "
        + str(output_lut_three_dimension_size)
        + "\n"
        + "DOMAIN_MIN 0.0 0.0 0.0\n"
        + "DOMAIN_MAX 1.0 1.0 1.0\n"
    )
    sample_rows = lut_cube.reshape((-1, 3))
    text_buffer = StringIO()
    sample_format = "%." + str(cube_sample_decimal_places) + "f"
    numpy.savetxt(text_buffer, sample_rows, fmt=sample_format)
    return header_text + text_buffer.getvalue()  # complete .cube file body


def cube_convert_hald_png_file(
    input_hald_png_path: str,
    output_cube_file_path: str,
    cube_title: str,
    output_lut_three_dimension_size: Optional[int],
) -> None:
    """
    Load one HALD PNG, optionally resize the 3D table, and write a .cube.

    output_lut_three_dimension_size None means keep the PNG native size.
    Raises CubeConversionError on a bad PNG, a non-HALD image, or a
    size that is larger than native. Overwrites output_cube_file_path.
    """
    png_file_bytes = file_io_read_bytes(input_hald_png_path)
    rgb_integer_array, bit_depth, image_width, image_height = (
        png_image_decode_from_bytes(png_file_bytes)
    )
    native_lut_three_dimension_size = hald_validate_pixel_count(
        image_width,
        image_height,
    )

    if output_lut_three_dimension_size is None:
        chosen_lut_three_dimension_size = native_lut_three_dimension_size
    else:
        if output_lut_three_dimension_size < minimum_lut_three_dimension_size:
            raise CubeConversionError(
                "Requested --size "
                + str(output_lut_three_dimension_size)
                + " is below "
                + str(minimum_lut_three_dimension_size)
                + "."
            )
        else:
            if (
                output_lut_three_dimension_size
                > native_lut_three_dimension_size
            ):
                raise CubeConversionError(
                    "Requested --size "
                    + str(output_lut_three_dimension_size)
                    + " is larger than this PNG native size "
                    + str(native_lut_three_dimension_size)
                    + ". This tool only downsamples."
                )
            else:
                chosen_lut_three_dimension_size = (
                    output_lut_three_dimension_size
                )

    maximum_sample_value = float((1 << bit_depth) - 1)
    rgb_normalized_array = (
        rgb_integer_array.astype(numpy.float64) / maximum_sample_value
    )
    native_lut_cube = lut_reshape_flat_pixels_to_cube(
        rgb_normalized_array,
        native_lut_three_dimension_size,
    )
    output_lut_cube = lut_resize_trilinear(
        native_lut_cube,
        native_lut_three_dimension_size,
        chosen_lut_three_dimension_size,
    )
    cube_file_text = cube_build_file_text(
        output_lut_cube,
        chosen_lut_three_dimension_size,
        cube_title,
    )
    file_io_write_text(output_cube_file_path, cube_file_text)
    log_info(
        "Wrote "
        + output_cube_file_path
        + " (LUT_3D_SIZE "
        + str(chosen_lut_three_dimension_size)
        + ", "
        + str(bit_depth)
        + "-bit source, native "
        + str(native_lut_three_dimension_size)
        + ")"
    )
    return  # one .cube written


# =============================================================================
# DIRECTORY BATCH
# =============================================================================

def batch_collect_png_paths(input_directory: str) -> List[str]:
    """
    Build full paths for every .png in input_directory (not recursive).

    Returns a sorted list of full paths. Raises CubeConversionError if
    the directory cannot be read or has no PNG files.
    """
    directory_path = Path(input_directory)
    png_file_names = file_io_list_png_file_names(str(directory_path))
    if len(png_file_names) == 0:
        raise CubeConversionError(
            "No "
            + png_input_file_extension
            + " files in "
            + input_directory
            + "."
        )
    else:
        png_paths = [
            str(directory_path / png_file_name)
            for png_file_name in png_file_names
        ]
        return png_paths  # full paths of PNG files to convert


def batch_convert_a_png_file(
    input_hald_png_path: str,
    output_directory_path: Optional[Path],
    output_lut_three_dimension_size: Optional[int],
) -> None:
    """
    Convert one PNG during directory batch mode.

    If output_directory_path is None, the .cube is written next to the
    PNG. Otherwise the .cube uses the PNG stem inside that directory.
    TITLE is the PNG file name without the extension.
    """
    input_path = Path(input_hald_png_path)
    if output_directory_path is None:
        output_cube_file_path = str(input_path.with_suffix(cube_file_extension))
    else:
        output_cube_file_path = str(
            output_directory_path / (input_path.stem + cube_file_extension)
        )
    cube_title = input_path.stem
    cube_convert_hald_png_file(
        input_hald_png_path=input_hald_png_path,
        output_cube_file_path=output_cube_file_path,
        cube_title=cube_title,
        output_lut_three_dimension_size=output_lut_three_dimension_size,
    )
    return  # one batch file written


def batch_convert_directory(
    input_directory: str,
    output_directory: Optional[str],
    output_lut_three_dimension_size: Optional[int],
) -> int:
    """
    Convert every .png in input_directory to a .cube file.

    output_directory None writes each .cube next to its PNG. Otherwise
    cubes go in output_directory using the PNG stem. Runs conversions
    on a thread pool. Returns the number of files that failed.
    """
    png_paths = batch_collect_png_paths(input_directory)
    if output_directory is not None:
        file_io_create_directory(output_directory)
        output_directory_path = Path(output_directory)
    else:
        output_directory_path = None

    worker_count = conversion_worker_thread_count
    if worker_count <= 0:
        detected_cpu_count = os.cpu_count()
        if detected_cpu_count is None:
            worker_count = 1
        else:
            if detected_cpu_count < 1:
                worker_count = 1
            else:
                worker_count = detected_cpu_count
    else:
        pass
    if worker_count > len(png_paths):
        worker_count = len(png_paths)
    else:
        pass

    failed_file_count = 0
    completed_file_count = 0
    log_info(
        "Batch converting "
        + str(len(png_paths))
        + " PNG file(s) from "
        + input_directory
        + " with "
        + str(worker_count)
        + " worker(s)."
    )
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_map = {
            executor.submit(
                batch_convert_a_png_file,
                png_path,
                output_directory_path,
                output_lut_three_dimension_size,
            ): png_path
            for png_path in png_paths
        }
        for completed_future in as_completed(future_map):
            source_png_path = future_map[completed_future]
            try:
                completed_future.result()
                completed_file_count += 1
            except CubeConversionError as conversion_error:
                failed_file_count += 1
                log_error(
                    "Failed "
                    + source_png_path
                    + ": "
                    + str(conversion_error)
                )
            except Exception as unexpected_error:
                failed_file_count += 1
                log_error(
                    "Failed "
                    + source_png_path
                    + ": "
                    + str(unexpected_error)
                )

    log_info(
        "Batch done: "
        + str(completed_file_count)
        + " converted, "
        + str(failed_file_count)
        + " failed."
    )
    return failed_file_count  # 0 means every PNG produced a .cube


if __name__ == "__main__":
    main()
