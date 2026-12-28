import { useEffect, useRef, useState } from 'react';
import { Loader2, Crop, X } from 'lucide-react';
import { Button } from './ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';

const MAX_BYTES = 2 * 1024 * 1024;
const ALLOWED = ['image/jpeg', 'image/jpg', 'image/png'];

/** Checks the real image content, not just the extension. */
export const validatePassportPhoto = (file) =>
  new Promise((resolve) => {
    if (!ALLOWED.includes((file.type || '').toLowerCase())) {
      resolve('The photograph must be a JPG, JPEG or PNG image.');
      return;
    }
    if (file.size > MAX_BYTES) {
      resolve('The photograph must be 2 MB or smaller.');
      return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      if (img.naturalWidth < 150 || img.naturalHeight < 150) {
        resolve('The photograph is too small — use at least 150 x 150 pixels.');
      } else {
        resolve(null);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve('This file is not a readable image. Please choose a valid JPG or PNG photograph.');
    };
    img.src = url;
  });

/** Preview + passport (3:4) crop before the photograph is uploaded. */
export const PassportPhotoDialog = ({ file, open, onCancel, onConfirm, busy }) => {
  const canvasRef = useRef(null);
  const [src, setSrc] = useState(null);
  const [zoom, setZoom] = useState(1);
  const [img, setImg] = useState(null);

  useEffect(() => {
    if (!file) { setSrc(null); setImg(null); return; }
    const url = URL.createObjectURL(file);
    const i = new Image();
    i.onload = () => { setImg(i); setSrc(url); setZoom(1); };
    i.src = url;
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    if (!img || !canvasRef.current) return;
    const W = 300, H = 400;
    const c = canvasRef.current;
    c.width = W; c.height = H;
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, W, H);
    const scale = Math.max(W / img.naturalWidth, H / img.naturalHeight) * zoom;
    const w = img.naturalWidth * scale, h = img.naturalHeight * scale;
    ctx.drawImage(img, (W - w) / 2, (H - h) / 2, w, h);
  }, [img, zoom]);

  const confirm = () => {
    canvasRef.current.toBlob((blob) => onConfirm(blob), 'image/jpeg', 0.92);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onCancel(); }}>
      <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-md" data-testid="passport-photo-dialog">
        <DialogHeader>
          <DialogTitle style={{ fontFamily: 'Outfit' }}>Passport-size Photograph</DialogTitle>
          <DialogDescription>
            Position your photograph inside the frame. It is cropped to a passport ratio (3:4).
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col items-center gap-4">
          {!src ? <Loader2 className="w-5 h-5 animate-spin text-slate-400 my-10" /> : (
            <canvas ref={canvasRef} className="rounded-xl border border-slate-200 shadow-sm"
              style={{ width: 180, height: 240 }} data-testid="passport-photo-preview" />
          )}
          <div className="w-full">
            <label className="text-xs text-slate-500">Zoom</label>
            <input type="range" min="1" max="2.5" step="0.05" value={zoom}
              onChange={(e) => setZoom(parseFloat(e.target.value))}
              className="w-full accent-[#063c88]" data-testid="passport-photo-zoom" />
          </div>
          <div className="flex gap-2 w-full">
            <Button variant="outline" className="rounded-lg flex-1" onClick={onCancel} disabled={busy}
              data-testid="passport-photo-cancel"><X className="w-4 h-4 mr-1" /> Cancel</Button>
            <Button className="rounded-lg flex-1 bg-[#063c88] hover:bg-[#052e68]" onClick={confirm}
              disabled={busy || !src} data-testid="passport-photo-confirm">
              {busy ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Crop className="w-4 h-4 mr-1" />}
              Use photograph
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
};
