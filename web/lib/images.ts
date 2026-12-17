// Attached images, for showing in the chat. The server wants the token with every request, which an
// <img> can't send, and the page may only show images from itself or `data:` addresses. So the image
// is fetched with the token and handed to <img> as a data: address: a small one for the conversation,
// the whole image when it is opened.

import { api } from "./api";

const THUMB = 480; // the longer side of a thumbnail, in pixels: sharp at the size it is shown, on dense screens too
const thumbs = new Map<string, Promise<string>>();

/** How big an image of `width` × `height` is drawn so that its longer side is at most `max`. Never enlarged. */
export function fit(width: number, height: number, max: number): { width: number; height: number } {
  const scale = Math.min(1, max / Math.max(width, height, 1));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

function dataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error ?? new Error("could not read the image"));
    reader.readAsDataURL(blob);
  });
}

async function shrink(blob: Blob): Promise<string> {
  const bitmap = await createImageBitmap(blob);
  try {
    const size = fit(bitmap.width, bitmap.height, THUMB);
    if (size.width === bitmap.width && blob.size < 200_000) return dataUrl(blob); // small already
    const canvas = document.createElement("canvas");
    canvas.width = size.width;
    canvas.height = size.height;
    canvas.getContext("2d")!.drawImage(bitmap, 0, 0, size.width, size.height);
    return canvas.toDataURL("image/webp", 0.85); // browsers that can't write WebP answer with PNG
  } finally {
    bitmap.close();
  }
}

/** A small version of an attached image, as a data: address. Kept, so a conversation loads each once. */
export function thumbnail(id: string): Promise<string> {
  let made = thumbs.get(id);
  if (!made) {
    made = api.image(id).then(shrink);
    thumbs.set(id, made);
    made.catch(() => thumbs.delete(id)); // a failure is not remembered: the next look tries again
  }
  return made;
}

/** The whole attached image, as a data: address. */
export const fullImage = (id: string): Promise<string> => api.image(id).then(dataUrl);
