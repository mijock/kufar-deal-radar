from aiogram.fsm.state import State, StatesGroup


class AddCategoryStates(StatesGroup):
    waiting_url = State()
    waiting_name = State()
    waiting_price_range = State()
    waiting_stop_words = State()
    waiting_reference_config = State()
    waiting_adjustments = State()


class EditCategoryStates(StatesGroup):
    waiting_value = State()
