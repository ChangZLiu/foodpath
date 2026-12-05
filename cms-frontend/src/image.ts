/** Shrinks a phone photo before upload: long edge at most 1568 px (what Claude reads at full detail), JPEG. A 4-12 MB
 * phone photo becomes a few hundred KB, which uploads quickly on pantry Wi-Fi and stays under the 4 MB upload cap. */
export const MAX_EDGE = 1568;

export function fitWithin(w: number, h: number, max = MAX_EDGE): { w: number; h: number } {
  const scale = Math.min(1, max / Math.max(w, h));
  return { w: Math.max(1, Math.round(w * scale)), h: Math.max(1, Math.round(h * scale)) };
}

export async function shrink(file: File): Promise<Blob> {
  // createImageBitmap applies the EXIF orientation, so sideways phone photos come out upright
  const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' } as ImageBitmapOptions);
  const { w, h } = fitWithin(bmp.width, bmp.height);
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  canvas.getContext('2d')!.drawImage(bmp, 0, 0, w, h);
  bmp.close();
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('Could not read that image.'))), 'image/jpeg', 0.85));
}
