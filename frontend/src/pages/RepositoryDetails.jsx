import { Navigate } from 'react-router-dom';

// Repository selection and connection are handled on the GitHub integration page.
export default function RepositoryDetails() {
  return <Navigate to="/integrations/github" replace />;
}
