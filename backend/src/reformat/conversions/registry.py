from reformat.schemas import Operation

RASTER = ["jpg", "png", "webp", "avif", "tiff", "bmp"]
IMAGE_SETTINGS = ["resize", "quality", "auto_orient", "strip_metadata", "background"]

OPERATIONS = [
    Operation(
        id="image_to_image",
        title="Convert images",
        inputs=RASTER,
        outputs=RASTER,
        settings=IMAGE_SETTINGS,
    ),
    Operation(
        id="heic_to_image",
        title="Convert HEIC / HEIF",
        inputs=["heic", "heif"],
        outputs=RASTER,
        settings=IMAGE_SETTINGS,
    ),
    Operation(
        id="svg_to_image",
        title="Rasterize SVG",
        inputs=["svg"],
        outputs=RASTER,
        settings=["width", "height", "background"],
    ),
    Operation(
        id="images_to_pdf",
        title="Images to PDF",
        inputs=RASTER + ["heic", "heif"],
        outputs=["pdf"],
        settings=["order", "page_size", "margins", "orientation"],
    ),
    Operation(
        id="pdf_to_images",
        title="PDF pages to images",
        inputs=["pdf"],
        outputs=["png", "jpg", "webp"],
        settings=["pages", "dpi"],
    ),
    Operation(
        id="image_to_ico",
        title="Create an icon",
        inputs=RASTER + ["heic", "heif"],
        outputs=["ico"],
        settings=["sizes", "background"],
    ),
    Operation(
        id="app_icons",
        title="App icon generator",
        inputs=RASTER + ["heic", "heif"],
        outputs=["zip"],
        settings=["platforms", "fit", "padding", "background"],
    ),
]
