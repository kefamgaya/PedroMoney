from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def confirm_action_keyboard(action_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Confirm", callback_data=f"confirm:{action_id}"),
                InlineKeyboardButton(text="Cancel", callback_data=f"cancel:{action_id}"),
            ]
        ]
    )


def roast_level_keyboard(current: int) -> InlineKeyboardMarkup:
    rows = []
    for level in (1, 2, 3, 4, 5):
        marker = "x" if level == current else " "
        rows.append(
            [InlineKeyboardButton(text=f"[{marker}] roast {level}", callback_data=f"roast:{level}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)
