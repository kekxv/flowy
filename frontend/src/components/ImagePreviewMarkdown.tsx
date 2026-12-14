import { useEffect, useMemo, useRef, useState, type ComponentProps } from 'react'
import { X } from 'lucide-react'
import MarkdownContent from './MarkdownContent'
import type { Components } from 'react-markdown'

type Props = Omit<ComponentProps<typeof MarkdownContent>, 'components'> & {
  components?: Components
}

/** Markdown renderer with an accessible lightbox for inline images. */
export default function ImagePreviewMarkdown({ components, ...props }: Props) {
  const [image, setImage] = useState<{ src: string; alt: string } | null>(null)
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!image || !dialog) return
    if (dialog.showModal) dialog.showModal()
    else dialog.setAttribute('open', '')
    return () => { if (dialog.open && dialog.close) dialog.close() }
  }, [image])

  // Keep the renderer type stable. ReactMarkdown uses component identity when
  // reconciling nodes; recreating this function on every live edit remounts all
  // rendered images and makes the browser's scroll anchoring jump the preview.
  const imageComponent = useMemo<Components['img']>(() => ({ src, alt }) => {
    if (!src) return null
    return <button type="button" className="my-2 inline-flex max-w-full cursor-zoom-in rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500" aria-label={`放大图片：${alt || '图片'}`} onClick={() => setImage({ src, alt: alt || '图片' })}>
      <img src={src} alt={alt || ''} loading="lazy" className="max-h-[70vh] max-w-full rounded-lg object-contain" />
    </button>
  }, [])
  const markdownComponents = useMemo(() => ({ ...components, img: imageComponent }), [components, imageComponent])

  return <>
    <MarkdownContent {...props} components={markdownComponents} />
    <dialog ref={dialogRef} className="image-preview-dialog" aria-label={image?.alt || '图片预览'} onCancel={() => setImage(null)} onClick={event => { if (event.target === event.currentTarget) setImage(null) }}>
      {image && <div className="image-preview-shell">
        <button type="button" className="image-preview-close" aria-label="关闭图片预览" onClick={() => setImage(null)}><X size={22} /></button>
        <img src={image.src} alt={image.alt} className="image-preview-full" />
        {image.alt !== '图片' && <p className="image-preview-caption">{image.alt}</p>}
      </div>}
    </dialog>
  </>
}
