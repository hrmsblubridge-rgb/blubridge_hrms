import sys, io, os
import fitz
import numpy as np
from PIL import Image

def gen(path, target_mb):
    doc = fitz.open()
    target = target_mb * 1024 * 1024
    i = 0
    while True:
        arr = (np.random.rand(1400, 1400, 3) * 255).astype('uint8')
        b = io.BytesIO()
        Image.fromarray(arr).save(b, format='JPEG', quality=92)
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 40), f"TESTDOC page {i+1}")
        page.insert_image(fitz.Rect(30, 60, 565, 800), stream=b.getvalue())
        i += 1
        cur = len(doc.tobytes())
        if cur >= target:
            break
    doc.save(path)
    print(path, os.path.getsize(path) / 1024 / 1024, "MB", i, "pages")

gen(sys.argv[1], float(sys.argv[2]))
