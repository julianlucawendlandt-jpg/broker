// A term's definition (planning frontend spec W-5): a small button beside the plain words that
// shows the definition on hover and keyboard focus. The definition is also the button's
// description, so a screen reader reads it without opening anything. It sits beside a label,
// never inside one, so it does not become part of the control's name.
import { useId } from 'react';

export function Term({ name, definition }: { name: string; definition: string }) {
  const id = useId();
  return (
    <span className="term">
      <button
        type="button"
        className="term-info"
        aria-label={`About ${name}`}
        aria-describedby={id}
      >
        ?
      </button>
      <span role="tooltip" id={id} className="term-tip">
        {definition}
      </span>
    </span>
  );
}
