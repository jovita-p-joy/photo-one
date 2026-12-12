import {serverOnly} from '../demo/FullVersionOnly';
import {RegisterPage} from './pages';
import {mount} from '../ui/mount';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Creating an account', <RegisterPage />));
