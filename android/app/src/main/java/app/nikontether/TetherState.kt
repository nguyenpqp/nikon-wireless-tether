package app.nikontether

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

sealed interface TetherState {
    data object Stopped : TetherState
    data class Running(val received: Int = 0, val last: String? = null) : TetherState
    data class Failed(val message: String) : TetherState

    companion object {
        internal val current = MutableStateFlow<TetherState>(Stopped)
        val flow: StateFlow<TetherState> = current
    }
}
