import {serverOnly} from '../demo/FullVersionOnly';
import {LoginPage} from './pages';
import {mount} from '../ui/mount';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Logging in', <LoginPage />));
