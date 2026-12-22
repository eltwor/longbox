import { Modal } from "../../Modal";
import { buttonSecondary } from "./kit";

/**
 * D160: the cover, big enough to look at, on a phone.
 *
 * Below `md` the entity header's cover is a `w-20` thumbnail — the size the owner asked
 * for when he said the title was squished beside a `w-28` one — and a thumbnail is not
 * a picture. So the thumbnail is a button that opens this: the same image at the width
 * of the screen, in the Modal the rest of the app already uses for a panel.
 *
 * `Modal` owns everything the interaction needs and nothing here repeats it: Escape, the
 * backdrop click through `onCancel`, the dialog role and label, and focus returning to
 * whatever was focused when it opened (the thumbnail). There is no second mechanism.
 *
 * Desktop never reaches this: D170 put the trigger on the cover image itself and
 * its click handler returns immediately from `48rem` up, so with no trigger there
 * is nothing to open.
 */
export function CoverLightbox({
  open,
  src,
  alt,
  onClose,
}: {
  open: boolean;
  /** The URL the header is already showing. A lightbox with no image draws nothing. */
  src: string | null;
  /** The entity's name, for the image's own label. */
  alt: string;
  onClose: () => void;
}) {
  return (
    <Modal
      open={open}
      title={alt ? `${alt} — cover` : "Cover"}
      onCancel={onClose}
      footer={
        <button type="button" data-cover-lightbox-close onClick={onClose} className={buttonSecondary}>
          Close
        </button>
      }
    >
      {src ? (
        <img
          data-cover-lightbox-image="true"
          src={src}
          alt={alt}
          className="mx-auto block w-full rounded-lg"
        />
      ) : null}
    </Modal>
  );
}
